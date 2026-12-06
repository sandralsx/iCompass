import copy
import hashlib
import json
from fastapi import HTTPException
from sqlalchemy import select, update
from .workflow_models import WorkflowRecord as Record, WorkflowRevision, WorkflowSchema
from .models import now_iso

KINDS = {
    "interview",
    "preferences",
    "journey",
    "university",
    "program",
    "intake",
    "candidate",
    "comparison",
    "application",
    "task",
    "gap",
    "conversation",
    "message",
    "file",
    "extraction",
    "experience",
    "education",
    "exam",
    "material",
    "recommender",
    "contact_draft",
    "document_requirement",
    "document",
    "document_version",
    "template",
    "export",
    "source",
    "recommendation",
    "application_brief",
}


def dump(row):
    data = copy.deepcopy(row.data)
    if row.kind == 'gap' or (row.kind == 'recommendation' and data.get('scope') == 'coordinator'):
        from .agents.evidence_bindings import VERSION

        if data.get('evidence_checker_version') != VERSION:
            # Read-time invalidation preserves historical data and revisions.
            data.update(stale=True, stale_reason='证据校验规则已更新，请重新生成并核对结果。')
    return {
        "id": row.id,
        "kind": row.kind,
        "revision": row.revision,
        "data": data,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def records(session, kind=None):
    query = select(Record).order_by(Record.created_at)
    if kind:
        query = query.where(Record.kind == kind)
    return [
        r for r in session.scalars(query) if not (r.kind == "experience" and r.data.get("archived"))
    ]


def get(session, rid, kind=None):
    row = session.get(Record, rid)
    if row is None or (kind and row.kind != kind):
        raise HTTPException(404, "找不到这条工作区记录。")
    return row


def create(session, kind, data, rid=None, reason="created"):
    if kind not in KINDS:
        raise HTTPException(422, "不支持的记录类型。")
    row = Record(kind=kind, data=copy.deepcopy(data), **({"id": rid} if rid else {}))
    session.add(row)
    session.flush()
    session.add(
        WorkflowRevision(record_id=row.id, revision=1, data=copy.deepcopy(data), reason=reason)
    )
    return row


def change(session, row, data, expected=None, reason="edited"):
    expected = row.revision if expected is None else expected
    if expected != row.revision:
        raise HTTPException(409, "记录已有更新，请刷新后再保存；你的输入尚未覆盖新版本。")
    rev, stamp = expected + 1, now_iso()
    result = session.execute(
        update(Record)
        .where(Record.id == row.id, Record.revision == expected)
        .values(data=copy.deepcopy(data), revision=rev, updated_at=stamp)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise HTTPException(409, "保存冲突，请读取新版本后重试。")
    session.add(
        WorkflowRevision(record_id=row.id, revision=rev, data=copy.deepcopy(data), reason=reason)
    )
    session.expire(row)
    session.refresh(row)
    return row


def upsert_singleton(session, kind, data, expected=None):
    row = session.get(Record, kind)
    return change(session, row, data, expected) if row else create(session, kind, data, rid=kind)


def mark_stale(session, reason, exclude=(), changed_kind=None, changed_id=None):
    for row in records(session):
        if (
            row.kind not in {"gap", "recommendation", "document"}
            or row.id in exclude
            or row.data.get("stale")
        ):
            continue
        affected = True
        if changed_kind == "material":
            affected = row.kind == "document" and changed_id in row.data.get("material_ids", [])
        elif changed_kind == "program":
            affected = (
                row.kind in {"gap", "document"} and row.data.get("program_id") == changed_id
            ) or (
                row.kind == "recommendation"
                and any(x.get("program_id") == changed_id for x in row.data.get("items", []))
            )
        elif changed_kind == "document_requirement":
            affected = row.kind == "document" and row.data.get("requirement_id") == changed_id
        elif changed_kind == "recommender":
            affected = row.kind == "gap" or (
                row.kind == "document" and row.data.get("recommender_id") == changed_id
            )
        elif changed_kind == "candidate":
            affected = row.kind == "recommendation"
        elif changed_kind == "application":
            affected = row.kind == "recommendation"
        elif changed_kind == "intake":
            affected = row.kind in {"gap", "document"} and row.data.get("intake_id") == changed_id
        if affected:
            change(
                session,
                row,
                {**row.data, "stale": True, "stale_reason": reason},
                reason="dependency_changed",
            )


def fingerprint(payload):
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def migrate(session):
    if session.get(WorkflowSchema, 1) is None:
        session.add(WorkflowSchema(version=1))
        session.flush()
