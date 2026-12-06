"""Workspace restore, integrity checks and conservative legacy migration."""

import copy
import re
import threading

MIGRATION_LOCK = threading.RLock()
from pathlib import Path
from fastapi import HTTPException
from sqlalchemy import select
from .workflow_models import WorkflowRecord as Record, WorkflowRun, WorkflowSchema
from .workflow_store import create, change, records, get, dump, fingerprint, migrate
from .workflow_schemas import SCHEMAS, Preferences
from .models import Program, Application, Source
from .advising import state_data, institution_domain
from .workflow_catalog import CATALOG, GROUPS, UNIVERSITIES

REFERENCE_TYPES = {
    "program_id": "program",
    "intake_id": "intake",
    "application_id": "application",
    "requirement_id": "document_requirement",
    "recommender_id": "recommender",
    "conversation_id": "conversation",
    "template_id": "template",
}
LIST_REFERENCES = {
    "application_ids": "application",
    "material_ids": "material",
    "experience_ids": "experience",
    "source_ids": "source",
    "dependencies": "task",
    "allowed_document_ids": "document",
}


def validate_record(session, kind, data, row=None):
    if kind not in SCHEMAS and kind not in {"comparison", "conversation", "education"}:
        raise HTTPException(422, "这个记录类型需要通过对应操作创建。")
    if kind in SCHEMAS:
        data = SCHEMAS[kind].model_validate(data).model_dump(mode="json")
    if kind == "recommender":
        email = data.get("email", "").strip()
        if row is None and not email:
            raise HTTPException(422, "请填写推荐人邮箱。")
        if email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise HTTPException(422, "请填写有效的推荐人邮箱。")
        data["email"] = email
    for key, typ in REFERENCE_TYPES.items():
        if data.get(key):
            get(session, data[key], typ)
    for key, typ in LIST_REFERENCES.items():
        for rid in data.get(key, []):
            if rid == (row.id if row else None):
                raise HTTPException(422, "记录不能依赖自己。")
            get(session, rid, typ)
    if kind in {"application", "interview"}:
        from .workflow_web import validate_url

        link = (
            data.get("tracking", {}).get("portal_url", "")
            if kind == "application"
            else data.get("source_url", "")
        )
        if link:
            try:
                validate_url(link)
            except ValueError as e:
                raise HTTPException(422, str(e))
        if kind == "application":
            if row and data["tracking"].get("completed_requirements", []) != row.data.get(
                "tracking", {}
            ).get("completed_requirements", []):
                from .workflow_materials import requirement_items, completed_ids

                items = requirement_items(session, row)
                allowed = {i["id"] for i in items}
                required = {
                    i["id"] for i in items if i.get("necessity") not in {"recommended", "optional"}
                }
                completed = set(data["tracking"].get("completed_requirements", []))
                prior = set(row.data.get("tracking", {}).get("completed_requirements", []))
                legacy = {rid for item in items for rid in item.get("legacy_ids", [])}
                if completed - allowed - prior - legacy:
                    raise HTTPException(422, "请选择该项目已有的材料或要求。")
                completed = set(completed_ids(items, completed))
                data["tracking"]["completed_requirements"] = sorted(completed)
                data["tracking"]["draft_status"] = (
                    "ready"
                    if required and required <= completed
                    else "preparing"
                    if completed
                    else "not_started"
                )
            for document_id in data["tracking"]["selected_document_ids"]:
                document = get(session, document_id, "document")
                if document.data.get("application_id") not in {
                    None,
                    row.id if row else None,
                } or document.data.get("program_id") not in {None, data["program_id"]}:
                    raise HTTPException(422, "所选文书属于其他申请项目。")
    if kind == "task" and row:

        def ancestors(rid, seen):
            if rid == row.id:
                raise HTTPException(422, "任务依赖形成循环。")
            if rid in seen:
                return
            seen.add(rid)
            for other in get(session, rid, "task").data.get("dependencies", []):
                ancestors(other, seen)

        for dep in data.get("dependencies", []):
            ancestors(dep, set())
    if kind in {"candidate", "application", "document_requirement"} and data.get("intake_id"):
        if get(session, data["intake_id"], "intake").data["program_id"] != data.get("program_id"):
            raise HTTPException(422, "申请季与所选项目不一致。")
    if kind == "document":
        if data.get("requirement_id"):
            req = get(session, data["requirement_id"], "document_requirement").data
            for key in ("application_id", "program_id", "intake_id"):
                if data.get(key) and req.get(key) and data[key] != req[key]:
                    raise HTTPException(422, "文档与题目所属项目不一致。")
                if not data.get(key):
                    data[key] = req.get(key)
            data["type"] = req["type"]
        if data.get("application_id"):
            app = get(session, data["application_id"], "application").data
            for key in ("program_id", "intake_id"):
                if data.get(key) and app.get(key) and data[key] != app[key]:
                    raise HTTPException(422, "文档绑定了其他申请项目。")
                if not data.get(key):
                    data[key] = app.get(key)
        if data["type"] in {"academic_letter", "professional_letter"}:
            if not data.get("recommender_id"):
                raise HTTPException(422, "推荐信先选择真实推荐人。")
            recommender = get(session, data["recommender_id"], "recommender")
            expected = "academic" if data["type"] == "academic_letter" else "professional"
            if recommender.data["type"] != expected:
                raise HTTPException(422, "推荐信与推荐人的关系类型不一致。")
            data["draft_status"] = "for_recommender_review"
    if kind == "material":
        for ref in data.get("source_refs", []):
            if ref.get("kind") not in {"file", "message", "experience", "material"}:
                raise HTTPException(422, "素材来源类型无效。")
            get(session, ref.get("id"), ref["kind"])
    if kind == "program":
        from .workflow_web import validate_url

        validate_url(data["official_url"])
        data["official_domain"] = institution_domain(data["official_url"])
        for item in (
            list(data.get("fields", {}).values())
            + list(data.get("manual_checks", {}).values())
            + data.get("requirements", [])
        ):
            for sid in item.get("source_ids", []):
                src = get(session, sid, "source")
                if institution_domain(src.data.get("url", "")) != data["official_domain"]:
                    raise HTTPException(422, "招生事实不能引用另一所学校的来源。")
    if kind == "comparison":
        ids = list(dict.fromkeys(data.get("program_ids", [])))
        if not 2 <= len(ids) <= 4:
            raise HTTPException(422, "每次选择 2–4 个项目比较；候选池数量不受此限制。")
        for rid in ids:
            get(session, rid, "program")
        data = {
            "program_ids": ids,
            "group": data.get("group", "identity"),
            "fields": data.get("fields", []),
            "differences_only": bool(data.get("differences_only", False)),
        }
    if kind == "conversation":
        if data.get("role") not in {"advisor", "teacher"}:
            raise HTTPException(422, "请选择申请顾问或文书老师。")
        scope = data.get("scope", {"type": "workspace"})
        if scope.get("type") in {"program", "application", "document"}:
            get(session, scope.get("id"), scope["type"])
        elif scope.get("type") not in {"workspace", "shortlist", "planning"}:
            raise HTTPException(422, "无效的咨询范围。")
        managed = {
            key: copy.deepcopy(row.data[key])
            for key in ('summary', 'context_memory', 'last_message_id')
            if row and key in row.data
        }
        data = {
            "title": str(data.get("title", "新对话"))[:200],
            "role": data["role"],
            "scope": scope,
            "summary": "",
            "draft": str(data.get("draft", ""))[:15000],
            **managed,
        }
    return data


def file_root(session):
    db = Path(session.bind.url.database).resolve()
    root = db.parent / (db.stem + "-files")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _initialize_workflow(session):
    if session.get(WorkflowSchema, 1):
        return
    # Only add records. Never reseed over an edited workflow record or existing profile.
    old = state_data(session)
    intention = old["intention"]
    mapping = {r["label"]: r["id"] for r in CATALOG["countries"]}
    pref = Preferences().model_dump(mode="json")
    pref.update(
        directions=[intention["major"]] if intention.get("major") else [],
        undecided=not bool(intention.get("major")),
        countries=[mapping.get(x, x) for x in intention.get("countries", [])],
        notes=intention.get("preferences", ""),
    )
    if intention.get("major") or intention.get("countries"):
        pref["windows"] = [
            {
                "year": intention.get("entry_year"),
                "term": intention.get("entry_term", "unknown"),
                "month": None,
            }
        ]
    if intention.get("budget"):
        pref["budget"] = {
            "amount": intention["budget"] * 10000,
            "currency": "CNY",
            "basis": "total_budget",
        }
    if intention.get("orientation") in {"research", "employment"}:
        pref["goals"] = [intention["orientation"]]
    create(session, "preferences", pref, rid="preferences", reason="legacy_migration")
    create(
        session,
        "journey",
        {
            "last_path": "/programs",
            "onboarded": False,
            "background_signature": fingerprint(old["standard_profile"]),
        },
        rid="journey",
    )
    sources = {}
    for source in session.scalars(select(Source)):
        row = create(
            session,
            "source",
            {
                "url": source.url,
                "title": source.title,
                "observed_at": source.observed_at,
                "text": "",
                "origin": "legacy",
                "retrieved": False,
                "cycle": str(source.entry_year or "") + " " + (source.entry_term or ""),
            },
            rid="old-source-" + source.id,
        )
        sources[source.id] = row.id
    pmap = {}
    imap = {}
    for program in session.scalars(select(Program)):
        pid = "old-program-" + program.id
        fields = {
            f.key: {
                "value": f.value,
                "status": f.status
                if f.status in {"reviewed", "needs_review", "conflict"}
                else "not_found",
                "source_ids": [sources[f.source_id]] if f.source_id in sources else [],
                "quote": f.evidence_note or "",
                "cycle": "",
                "note": "沿用已有资料，未声称为本次官网研究。",
            }
            for f in program.facts
        }
        fields["overview"] = fields.pop("curriculum", {"value": None, "status": "not_researched"})
        data = {
            "university": program.university,
            "title": program.title,
            "degree": program.degree,
            "country": "US" if program.official_domain.endswith(".edu") else program.location,
            "city": program.location,
            "official_url": program.official_url,
            "official_domain": program.official_domain,
            "domain_status": "known_official",
            "fields": fields,
            "requirements": [],
            "source_ids": [sources[s.id] for s in program.sources if s.id in sources],
            "manual_checks": {},
            "legacy_id": program.id,
            "research_revision": 0,
            "note": "",
            "researched_at": None,
        }
        create(session, "program", data, rid=pid, reason="legacy_migration")
        pmap[program.id] = pid
        intake = create(
            session,
            "intake",
            {
                "program_id": pid,
                "year": program.entry_year,
                "term": program.entry_term,
                "month": None,
                "label": str(program.entry_year) + " " + program.entry_term,
                "source_ids": [],
            },
        )
        imap[program.id] = intake.id
        if program.id in old.get("shortlist_ids", []):
            create(
                session,
                "candidate",
                {
                    "program_id": pid,
                    "intake_id": intake.id,
                    "status": "candidate",
                    "tags": [],
                    "notes": "",
                    "rank": 0,
                    "reason": "原候选池",
                },
            )
    for app in session.scalars(select(Application)):
        if app.program_id not in pmap:
            continue
        migrated = create(
            session,
            "application",
            {
                "program_id": pmap[app.program_id],
                "intake_id": imap[app.program_id],
                "status": "preparing",
                "priority": 1,
                "reason": "原申请清单",
                "notes": "",
                "archived": False,
            },
        )
        for task in app.tasks:
            create(
                session,
                "task",
                {
                    "title": task.title,
                    "application_ids": [migrated.id],
                    "origin_key": "legacy:" + task.id,
                    "requirement_refs": [],
                    "dependencies": [],
                    "priority": "normal",
                    "official_due": None,
                    "official_timezone": None,
                    "suggested_date": None,
                    "user_date": None,
                    "status": "done" if task.completed else "todo",
                    "notes": "",
                    "user_edited": True,
                    "stale": False,
                    "stale_reason": "",
                },
            )
    migrate(session)
    session.commit()


def initialize_workflow(session):
    with MIGRATION_LOCK:
        _initialize_workflow(session)


def client_record(row):
    value = dump(row)
    data = value["data"]
    if row.kind == "source":
        data.pop("text", None)
    if row.kind == "document_version":
        text = data.pop("content", "")
        data["content_excerpt"] = text[:400]
        data["content_omitted"] = True
    if row.kind == "extraction":
        data["pages"] = [
            {**p, "text": p.get("text", "")[:1200], "text_truncated": len(p.get("text", "")) > 1200}
            for p in data.get("pages", [])
        ]
    return value


def snapshot(session):
    import os

    initialize_workflow(session)
    grouped = {}
    for row in records(session):
        grouped.setdefault(row.kind, []).append(client_record(row))
    state = state_data(session)
    journey = session.get(Record, "journey")
    signature = fingerprint(state["standard_profile"])
    if journey.data.get("background_signature") != signature:
        from .workflow_store import mark_stale

        mark_stale(session, "个人背景已更新，请复核相关分析和文书。")
        change(
            session,
            journey,
            {**journey.data, "background_signature": signature},
            reason="background_changed",
        )
        session.commit()
        grouped = {}
        for row in records(session):
            grouped.setdefault(row.kind, []).append(dump(row))
    from .workflow_runs import run_json

    runs = [
        run_json(r)
        for r in session.scalars(
            select(WorkflowRun).order_by(WorkflowRun.created_at.desc()).limit(40)
        )
    ]
    return {
        "background": state["standard_profile"],
        "background_status": state["profile_status"],
        "records": grouped,
        "runs": runs,
        "catalog": CATALOG,
        "groups": GROUPS,
        "universities": UNIVERSITIES,
        "capabilities": {
            "model": bool(os.getenv("DEEPSEEK_API_KEY", "").strip()),
            "pdf": True,
            "docx": True,
        },
        "schema_version": 1,
    }
