"""Versioned workflow API layered beside the retained background APIs."""

import copy
import os
import json
import re
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from .workflow_models import WorkflowRevision, WorkflowRun, AgentTask
from .workflow_schemas import (
    SaveRecord,
    PatchRecord,
    RunInput,
    UploadInput,
    PasteInput,
    Preferences,
    ProgramData,
    ExperienceData,
    MaterialData,
)
from .workflow_store import create, change, records, get, dump, fingerprint, mark_stale
from .workflow_core import snapshot, initialize_workflow, validate_record, file_root
from .workflow_files import save_upload, path_set, path_get, ALLOWED_PATHS, count_text
from .workflow_runs import execute_run, run_json
from .identity import current_identity
from .advising import state_data, StandardProfile, institution_domain
from .models import now_iso
from .task_queue import queued_mode, enqueue, cancel
from .interface_language import current_language
from .resume_import import blank_new_experience, resume_field_conflict, normalize_resume_field

AI_KINDS = {"advisor", "discover", "research", "recommend", "write", "contact", "coordinate"}
GUEST_AI_KINDS = {"advisor", "discover", "research", "recommend", "coordinate"}


def model_error(error):
    if isinstance(error, ValidationError):
        return HTTPException(
            422,
            "字段格式需要检查："
            + "；".join(str(e["loc"]) + " " + e["msg"] for e in error.errors())[:1000],
        )
    return error


def make_workflow_router(factory, catalog=None):
    router = APIRouter(prefix="/api/v1/workflow", tags=["workspace workflow"])

    def db():
        with factory() as session:
            session.info["catalog"] = catalog
            initialize_workflow(session)
            yield session

    def auth():
        if not current_identity.get().get("user_id"):
            raise HTTPException(401, "请先登录后使用 AI 或生成申请计划，已填内容会保留。")

    def writable(data):
        if len(json.dumps(data, ensure_ascii=False)) > 300000:
            raise HTTPException(422, "单条资料过长，请拆分保存。")

    @router.get("/state")
    def state(session=Depends(db)):
        return snapshot(session)

    @router.post("/background/save")
    def save_background(payload: dict, session=Depends(db)):
        """Save the profile editor and imported facts in one transaction."""
        from .advising import AdvisingState

        writable(payload)
        old = state_data(session)
        try:
            base = StandardProfile.model_validate(payload.get("base_profile")).model_dump(
                mode="json"
            )
            current = StandardProfile.model_validate(old["standard_profile"]).model_dump(
                mode="json"
            )
            profile = StandardProfile.model_validate(payload.get("profile")).model_dump(mode="json")
        except ValidationError as e:
            raise model_error(e)
        # A browser serializes 100.0 as 100. Compare normalized facts rather
        # than raw JSON hashes, while still rejecting genuinely stale edits.
        if base != current:
            raise HTTPException(409, "个人信息已在其他页面更新，请刷新后再保存。")
        pending = []
        seen = set()
        for item in payload.get("records", []):
            if not isinstance(item, dict) or item.get("kind") not in {
                "education",
                "experience",
                "exam",
            }:
                raise HTTPException(422, "个人资料类型无效。")
            if blank_new_experience(item):
                continue
            row = get(session, item["id"], item["kind"]) if item.get("id") else None
            if row:
                if row.id in seen or item.get("revision") != row.revision:
                    raise HTTPException(409, "补充资料已更新，请刷新后再保存。")
                seen.add(row.id)
            try:
                data = validate_record(session, item["kind"], item.get("data", {}), row)
            except ValidationError as e:
                raise model_error(e)
            pending.append((row, item["kind"], data))
        removed = []
        for item in payload.get("removed_experiences", []):
            row = get(session, item.get("id"), "experience")
            if row.id in seen or item.get("revision") != row.revision:
                raise HTTPException(409, "经历已更新，请刷新后再删除。")
            removed.append(row)
        extractions = []
        for eid in dict.fromkeys(payload.get("extraction_ids", [])):
            row = get(session, eid, "extraction")
            if row.data.get("merged"):
                raise HTTPException(409, "这份简历已导入，请刷新后再保存。")
            extractions.append(row)
        for row in removed:
            change(session, row, {**row.data, "archived": True}, reason="profile_editor_remove")
        for row, kind, data in pending:
            if row:
                if data != row.data:
                    change(session, row, data, reason="profile_editor")
            else:
                create(session, kind, data, reason="profile_editor")
        state = session.get(AdvisingState, 1)
        if not state:
            state = AdvisingState(id=1)
            session.add(state)
        state.data = {**old, "standard_profile": profile, "profile_started": True}
        for row in extractions:
            change(
                session,
                row,
                {**row.data, "merged": True, "merged_at": now_iso()},
                reason="profile_editor_import",
            )
        mark_stale(session, "个人信息已更新，请重新核对相关分析。")
        session.commit()
        return snapshot(session)

    @router.get("/catalog/programs")
    def catalog_programs(
        q: str = "",
        reference_limit: int = 40,
        offset: int = 0,
        sort: str = "default",
        session=Depends(db),
    ):
        from .workflow_discovery import library_rows
        from .catalog_sorting import sort_programs

        if catalog is None:
            raise HTTPException(503, "项目库暂不可用，请稍后重试。")
        if sort not in {"default", "qs", "usnews"}:
            raise HTTPException(422, "请选择 QS 或 US News 排序。")
        preferences = get(session, "preferences", "preferences").data
        results, _ = library_rows(session, catalog, preferences, q[:300], None)
        results, edition = sort_programs(catalog, results, sort)
        total = len(results)
        start, size = max(0, offset), max(10, min(reference_limit, 2000))
        return {
            "programs": results[start : start + size],
            "total": total,
            "ranking_edition": edition,
            "coverage": catalog.metadata(),
            "query_applied": True,
            "reference_more": start + size < total,
        }

    @router.get("/catalog/universities")
    def catalog_universities(q: str = "", session=Depends(db)):
        if catalog is None:
            raise HTTPException(503, "学校目录暂不可用。")
        return {
            "universities": catalog.university_index(
                get(session, "preferences", "preferences").data, q, 100
            ),
            "coverage": catalog.metadata(),
        }

    @router.get("/catalog/references/{rid}")
    def catalog_reference_detail(rid: str, session=Depends(db)):
        if catalog is None:
            raise HTTPException(503, "项目库暂不可用。")
        detail = catalog.reference_detail(rid)
        if not detail:
            raise HTTPException(404, "该条目录尚无本地详情。")
        university_id = detail.get('university_detail_id')
        return {
            "detail": detail,
            "university_detail": catalog.reference_detail(university_id) if university_id else None,
        }

    @router.post("/catalog/programs/{pid}/open")
    async def open_catalog_program(pid: str, session=Depends(db)):
        if pid.startswith("catalog-reference-"):
            from .source_import import open_reference

            row = await open_reference(session, catalog, pid.removeprefix("catalog-reference-"))
            session.commit()
            return dump(row)
        from .program_catalog import attach_program

        entry = catalog.data(pid.removeprefix("catalog-")) if catalog else None
        if not entry:
            raise HTTPException(404, "项目库中暂未找到这个项目。")
        row = attach_program(session, entry)
        session.commit()
        return dump(row)

    @router.post("/selection/order")
    def selection_order(payload: dict, session=Depends(db)):
        ids = payload.get("candidate_ids", [])
        if not isinstance(ids, list) or len(ids) > 1000 or len(ids) != len(set(ids)):
            raise HTTPException(422, "项目顺序无效。")
        rows = [get(session, rid, "candidate") for rid in ids]
        for index, row in enumerate(rows):
            change(session, row, {**row.data, "rank": index + 1}, reason="selection_reordered")
        session.commit()
        return {"ordered": ids}

    @router.post("/selection/{cid}/apply")
    def selection_apply(cid: str, payload: dict, session=Depends(db)):
        from .workflow_schemas import ApplicationData

        row = get(session, cid, "candidate")
        selected = payload.get("selected")
        if not isinstance(selected, bool):
            raise HTTPException(422, "请选择是否申请。")
        application = next(
            (
                a
                for a in records(session, "application")
                if a.data["program_id"] == row.data["program_id"]
                and a.data.get("intake_id") == row.data.get("intake_id")
            ),
            None,
        )
        if selected:
            if application:
                change(
                    session,
                    application,
                    {
                        **application.data,
                        "archived": False,
                        "status": "preparing"
                        if application.data.get("archived")
                        else application.data["status"],
                    },
                    reason="selection_confirmed",
                )
            else:
                application = create(
                    session,
                    "application",
                    ApplicationData(
                        program_id=row.data["program_id"],
                        intake_id=row.data.get("intake_id"),
                        priority=max(1, row.data.get("rank", 1)),
                        reason=row.data.get("reason", ""),
                    ).model_dump(mode="json"),
                )
        elif application:
            change(
                session,
                application,
                {**application.data, "archived": True},
                reason="selection_unchecked",
            )
        change(
            session,
            row,
            {**row.data, "status": "applying" if selected else "candidate"},
            reason="selection_checked",
        )
        session.commit()
        return {"candidate": dump(row), "application": dump(application) if application else None}

    @router.post("/selection/{cid}/remove")
    def selection_remove(cid: str, session=Depends(db)):
        from .workflow_agent_tools import remove_candidate

        result = remove_candidate(session, get(session, cid, "candidate"))
        session.commit()
        return result

    @router.get("/applications/{aid}/materials")
    def application_materials(aid: str, session=Depends(db)):
        from .workflow_materials import material_state

        return material_state(session, get(session, aid, "application"))

    @router.get("/records")
    def listing(kind: str | None = None, session=Depends(db)):
        return [dump(r) for r in records(session, kind)]

    @router.post("/records")
    def add(payload: SaveRecord, session=Depends(db)):
        writable(payload.data)
        try:
            data = validate_record(session, payload.kind, payload.data)
        except ValidationError as e:
            raise model_error(e)
        if payload.kind in {"candidate", "application"}:
            prior = next(
                (
                    r
                    for r in records(session, payload.kind)
                    if r.data["program_id"] == data["program_id"]
                    and r.data.get("intake_id") == data.get("intake_id")
                ),
                None,
            )
            if prior:
                if payload.kind == "candidate" and prior.data["status"] == "excluded":
                    change(session, prior, {**prior.data, "status": "candidate"}, reason="restored")
                    session.commit()
                if payload.kind == "application" and prior.data.get("archived"):
                    change(
                        session,
                        prior,
                        {**prior.data, "archived": False, "status": "preparing"},
                        reason="restored",
                    )
                    session.commit()
                return dump(prior)
        # Every new chat is an independent thread, even with the same role and scope.
        if payload.kind == "preferences":
            raise HTTPException(422, "请更新已有意向，不能另建重复意向。")
        row = create(session, payload.kind, data)
        if payload.kind in {
            "experience",
            "material",
            "education",
            "exam",
            "recommender",
            "application",
        }:
            mark_stale(
                session,
                "已补充资料或调整申请清单，请复核相关成果。",
                changed_kind=payload.kind,
                changed_id=row.id,
            )
        session.commit()
        return dump(row)

    @router.patch("/records/{rid}")
    def edit(rid: str, payload: PatchRecord, session=Depends(db)):
        row = get(session, rid)
        writable(payload.data)
        if row.kind not in {
            "interview",
            "preferences",
            "program",
            "intake",
            "candidate",
            "application",
            "task",
            "conversation",
            "education",
            "experience",
            "exam",
            "material",
            "recommender",
            "document_requirement",
            "document",
            "comparison",
            "contact_draft",
        }:
            raise HTTPException(422, "这类记录不能直接修改。")
        if row.kind == "contact_draft":
            data = {
                **row.data,
                "content": str(payload.data.get("content", row.data.get("content", "")))[:20000],
                "sent": False,
            }
        else:
            try:
                data = validate_record(session, row.kind, {**row.data, **payload.data}, row)
            except ValidationError as e:
                raise model_error(e)
        if row.kind == "task":
            data["user_edited"] = True
        if row.kind == "document" and data.get("content") != row.data.get("content"):
            create(
                session,
                "document_version",
                {
                    "document_id": row.id,
                    "base_revision": row.revision,
                    "action": "manual",
                    "content": data["content"],
                    "feedback": "用户手动保存",
                    "accepted": True,
                    "material_ids": data.get("material_ids", []),
                    "customization": [],
                },
            )
        change(session, row, data, payload.revision)
        if row.kind in {
            "preferences",
            "program",
            "intake",
            "application",
            "education",
            "experience",
            "exam",
            "material",
            "recommender",
            "document_requirement",
            "candidate",
        }:
            mark_stale(
                session,
                "背景、偏好或要求已更新；历史内容保留，请复核。",
                exclude=[row.id],
                changed_kind=row.kind,
                changed_id=row.id,
            )
        session.commit()
        return dump(row)

    @router.get("/records/{rid}")
    def read_record(rid: str, session=Depends(db)):
        return dump(get(session, rid))

    @router.get("/records/{rid}/history")
    def history(rid: str, session=Depends(db)):
        get(session, rid)
        return [
            {"revision": r.revision, "data": r.data, "reason": r.reason, "created_at": r.created_at}
            for r in session.scalars(
                select(WorkflowRevision)
                .where(WorkflowRevision.record_id == rid)
                .order_by(WorkflowRevision.revision.desc())
            )
        ]

    @router.post("/visit")
    def visit(payload: dict, session=Depends(db)):
        path = payload.get("path", "")
        if path not in {
            "/overview",
            "/programs",
            "/shortlist",
            "/compare",
            "/workspace",
            "/writing",
            "/background",
            "/portal",
            "/interview",
            "/progress",
        }:
            raise HTTPException(422, "无效工作区路径。")
        row = get(session, "journey", "journey")
        document_id = payload.get('document_id')
        if document_id is not None:
            if path != '/writing' or not isinstance(document_id, str):
                raise HTTPException(422, '文书位置无效。')
            get(session, document_id, 'document')
        query = payload.get('explore_query', row.data.get('explore_query', ''))
        if not isinstance(query, str) or len(query) > 300:
            raise HTTPException(422, '搜索关键词最多300个字符。')
        change(
            session,
            row,
            {
                **row.data,
                "last_path": path,
                "last_activity_path": path
                if path != "/overview"
                else row.data.get("last_activity_path"),
                'last_activity_at': now_iso()
                if path != '/overview'
                else row.data.get('last_activity_at'),
                'last_document_id': document_id or row.data.get('last_document_id'),
                "explore_mode": payload.get("explore_mode", row.data.get("explore_mode")),
                'explore_query': query,
                "onboarded": True,
            },
            reason="navigation",
        )
        session.commit()
        return {"ok": True}

    @router.post("/programs/import")
    def import_program(payload: dict, session=Depends(db)):
        from .workflow_web import validate_url

        url = str(payload.get("official_url", "")).strip().split("#")[0].rstrip("/")
        try:
            validate_url(url)
        except ValueError as e:
            raise HTTPException(422, str(e))
        prior = next(
            (r for r in records(session, "program") if r.data["official_url"].rstrip("/") == url),
            None,
        )
        if prior:
            return dump(prior)
        from .workflow_catalog import UNIVERSITIES

        university = next((u for u in UNIVERSITIES if u["domain"] == institution_domain(url)), None)
        try:
            data = ProgramData(
                university=str(
                    payload.get("university")
                    or (university["name"] if university else "待核对学校")
                ),
                title=str(payload.get("title") or "待核对项目名称"),
                degree=str(payload.get("degree") or "硕士"),
                country=str(
                    payload.get("country") or (university["country"] if university else "")
                ),
                city=university["city"] if university else "",
                official_url=url,
                official_domain=institution_domain(url),
                domain_status="known_official"
                if university
                or institution_domain(url).endswith(
                    (".edu", ".ac.uk", ".edu.hk", ".edu.sg", ".edu.au", ".edu.cn", ".ac.nz")
                )
                else "needs_review",
                note="官网链接由用户提供；项目身份和适用要求尚需研究或人工核对。",
            ).model_dump(mode="json")
        except ValidationError as e:
            raise model_error(e)
        row = create(session, "program", data)
        session.commit()
        return dump(row)

    @router.post("/programs/{pid}/sources")
    def source_text(pid: str, payload: dict, session=Depends(db)):
        program = get(session, pid, "program")
        from .workflow_web import validate_url

        url = str(payload.get("url", program.data["official_url"]))
        try:
            validate_url(url)
        except ValueError as e:
            raise HTTPException(422, str(e))
        if institution_domain(url) != program.data["official_domain"]:
            raise HTTPException(422, "来源需位于同一学校官方域名。")
        text = str(payload.get("text", ""))
        if not 40 <= len(text) <= 90000:
            raise HTTPException(422, "请粘贴 40–90000 字符的官方文字。")
        row = create(
            session,
            "source",
            {
                "url": url,
                "title": str(payload.get("title", "用户提供的官网文字"))[:300],
                "text": text,
                "cycle": str(payload.get("cycle", ""))[:100],
                "origin": "user_provided",
                "retrieved": False,
                "observed_at": now_iso(),
                "domain": program.data["official_domain"],
            },
        )
        change(
            session,
            program,
            {**program.data, "source_ids": [*program.data.get("source_ids", []), row.id]},
            reason="source_added",
        )
        session.commit()
        return dump(row)

    @router.post("/files")
    def upload(payload: UploadInput, session=Depends(db)):
        row = save_upload(session, payload)
        session.commit()
        return dump(row)

    @router.post("/files/paste")
    def paste(payload: PasteInput, session=Depends(db)):
        row = create(
            session,
            "file",
            {
                "name": payload.title + ".txt",
                "extension": ".txt",
                "size": len(payload.text.encode()),
                "purpose": payload.purpose,
                "status": "stored",
            },
        )
        (file_root(session) / (row.id + ".txt")).write_text(payload.text, encoding="utf-8")
        session.commit()
        return dump(row)

    @router.get("/files/{rid}/download")
    def download(rid: str, session=Depends(db)):
        row = get(session, rid)
        if row.kind not in {"file", "template", "export"}:
            raise HTTPException(404, "找不到文件。")
        path = file_root(session) / (row.id + row.data.get("extension", ".txt"))
        if not path.exists():
            raise HTTPException(404, "文件已缺失，已有记录仍保留。")
        name = re.sub(r'[\/:*?"<>|\r\n]', "_", row.data.get("name", "document"))[:180]
        return FileResponse(path, filename=name)

    @router.post("/extractions/{eid}/merge")
    def merge(eid: str, payload: dict, session=Depends(db)):
        extraction = get(session, eid, "extraction")
        if extraction.data.get("merged"):
            raise HTTPException(409, "这次解析已合并，请新建解析或手动修改。")
        old = state_data(session)
        signature = fingerprint(old["standard_profile"])
        if payload.get("profile_signature") != signature:
            raise HTTPException(409, "背景在核对期间已更新，请重新核对冲突后合并。")
        profile = copy.deepcopy(old["standard_profile"])
        for choice in payload.get("fields", []):
            try:
                item = extraction.data["fields"][int(choice["index"])]
            except (IndexError, KeyError, ValueError, TypeError):
                raise HTTPException(422, "无效字段选择。")
            if item["path"] not in ALLOWED_PATHS:
                raise HTTPException(422, "不支持该背景字段。")
            existing = path_get(profile, item["path"])
            value = normalize_resume_field(item['path'], choice.get("value", item["value"]))
            if resume_field_conflict(item['path'], existing, value) and not choice.get("overwrite"):
                raise HTTPException(409, "已有值冲突，需要明确选择覆盖后才会合并。")
            try:
                path_set(profile, item["path"], value)
            except (ValueError, TypeError):
                raise HTTPException(422, "字段值格式不正确。")
        try:
            profile = StandardProfile.model_validate(profile).model_dump(mode="json")
        except ValidationError as e:
            raise model_error(e)
        added = []
        for choice in payload.get("experiences", []):
            try:
                item = extraction.data["experiences"][int(choice["index"])]
                item = {**item, **choice.get("data", {}), "confirmed": True}
                item = ExperienceData.model_validate(item).model_dump(mode="json")
            except (IndexError, KeyError, ValueError, ValidationError):
                raise HTTPException(422, "经历选择或格式需要检查。")
            added.append(create(session, "experience", item).id)
        from .advising import AdvisingState

        state = session.get(AdvisingState, 1)
        if not state:
            state = AdvisingState(id=1)
            session.add(state)
        state.data = {**old, "standard_profile": profile}
        change(
            session,
            extraction,
            {
                **extraction.data,
                "merged": True,
                "merged_at": now_iso(),
                "added_experience_ids": added,
            },
            reason="user_confirmed_merge",
        )
        mark_stale(session, "用户已核对合并新资料，请复核受影响成果。")
        session.commit()
        return {"ok": True, "experience_ids": added}

    @router.post("/messages/{mid}/preferences")
    def accept_preferences(mid: str, payload: dict, session=Depends(db)):
        message = get(session, mid, "message")
        proposal = message.data.get("proposal")
        if not proposal:
            raise HTTPException(422, "此消息没有可接受的意向建议。")
        row = get(session, "preferences", "preferences")
        revision = payload.get("revision")
        if revision != message.data.get("preference_revision"):
            raise HTTPException(409, "建议基于旧意向，请先重新讨论。")
        previous = copy.deepcopy(row.data)
        change(
            session,
            row,
            Preferences.model_validate(proposal).model_dump(mode="json"),
            revision,
            reason="accepted_chat_proposal",
        )
        mark_stale(session, "已接受新的申请意向，旧推荐保留并标记待更新。")
        session.commit()
        return {"preferences": dump(row), "previous": previous}

    @router.post("/messages/{mid}/preferences/undo")
    def undo_preferences(mid: str, payload: dict, session=Depends(db)):
        message = get(session, mid, "message")
        applied = message.data.get("applied_preferences")
        if not applied:
            raise HTTPException(422, "这条消息没有可撤销的意向修改。")
        row = get(session, "preferences", "preferences")
        change(
            session,
            row,
            Preferences.model_validate(applied["previous"]).model_dump(mode="json"),
            applied["revision"],
            reason="undo_chat_instruction",
        )
        change(session, message, {**message.data, "applied_preferences": None}, reason="undone")
        mark_stale(session, "已撤销意向修改，请复核旧建议。")
        session.commit()
        return dump(row)

    @router.post("/messages/{mid}/materials")
    def accept_material(mid: str, payload: dict, session=Depends(db)):
        message = get(session, mid, "message")
        try:
            raw = message.data.get("material_proposals", [])[int(payload["index"])]
            raw = {k: v for k, v in raw.items() if k in MaterialData.model_fields}
            data = MaterialData.model_validate(
                {**raw, **payload.get("data", {}), "confirmed": True}
            ).model_dump(mode="json")
        except (IndexError, KeyError, ValueError, ValidationError):
            raise HTTPException(422, "素材建议需要核对完整后再接受。")
        data["source_ids"] = []
        index = int(payload["index"])
        prior = next(
            (
                r
                for r in records(session, "material")
                if r.data.get("conversation_message_id") == message.id
                and r.data.get("proposal_index") == index
            ),
            None,
        )
        if prior:
            return dump(prior)
        row = create(
            session,
            "material",
            {**data, "conversation_message_id": message.id, "proposal_index": index},
        )
        session.commit()
        return dump(row)

    @router.post("/applications/{aid}/requirement-checks")
    def requirement_check(aid: str, payload: dict, session=Depends(db)):
        from .workflow_schemas import ManualEvidenceCheck

        app = get(session, aid, "application")
        program = get(session, app.data["program_id"], "program")
        rid = str(payload.get("requirement_id", ""))
        if not any(r["id"] == rid for r in program.data.get("requirements", [])):
            raise HTTPException(404, "找不到这条项目要求。")
        evidence = payload.get("evidence_ids", [])
        for eid in evidence:
            if get(session, eid).kind not in {
                "file",
                "experience",
                "exam",
                "education",
                "material",
            }:
                raise HTTPException(422, "个人证据类型不适用。")
        try:
            checked = ManualEvidenceCheck(
                status=payload.get("status"),
                reason=payload.get("reason", ""),
                evidence_ids=evidence,
                program_revision=program.revision,
                profile_signature=fingerprint(state_data(session)["standard_profile"]),
                checked_at=now_iso(),
            ).model_dump(mode="json")
        except ValidationError as e:
            raise model_error(e)
        change(
            session,
            app,
            {**app.data, "manual_checks": {**app.data.get("manual_checks", {}), rid: checked}},
            payload.get("revision"),
            reason="manual_evidence_check",
        )
        session.commit()
        return dump(app)

    @router.post("/plans")
    def plan(payload: dict, session=Depends(db)):
        auth()
        from .workflow_plan import generate_plan

        ids = payload.get("application_ids", [])
        if not ids or len(ids) > 100:
            raise HTTPException(422, "请选择需要生成计划的申请项目。")
        result = generate_plan(session, list(dict.fromkeys(ids)))
        session.commit()
        return result

    @router.get("/documents/{did}/metrics")
    def metrics(did: str, session=Depends(db)):
        doc = get(session, did, "document")
        result = count_text(doc.data.get("content", ""))
        req = (
            get(session, doc.data["requirement_id"], "document_requirement")
            if doc.data.get("requirement_id")
            else None
        )
        limit = req.data.get("limit") if req else None
        unit = req.data.get("unit") if req else "unknown"
        result.update(
            limit=limit,
            unit=unit,
            over_limit=bool(limit and unit in result and result[unit] > limit),
        )
        return result

    @router.get("/versions/{vid}/diff")
    def version_diff(vid: str, session=Depends(db)):
        from difflib import SequenceMatcher

        version = get(session, vid, "document_version")
        doc = get(session, version.data["document_id"], "document")
        before = (
            doc.data.get("outline", "")
            if version.data["action"] == "outline"
            else version.data.get("selection", "")
            if version.data["action"] == "selection"
            else doc.data.get("content", "")
        )
        after = version.data.get("content", "")
        a = before.splitlines(keepends=True)
        b = after.splitlines(keepends=True)
        segments = [
            {"tag": tag, "before": "".join(a[i:j]), "after": "".join(b[k:l])}
            for tag, i, j, k, l in SequenceMatcher(None, a, b).get_opcodes()
        ]
        return {"document_revision": doc.revision, "version_id": vid, "segments": segments}

    @router.post("/versions/{vid}/accept")
    def accept_version(vid: str, payload: dict, session=Depends(db)):
        version = get(session, vid, "document_version")
        data = version.data
        doc = get(session, data["document_id"], "document")
        if data.get("accepted"):
            raise HTTPException(409, "这份建议已经接受。")
        if doc.revision != data["base_revision"] or payload.get("revision") != doc.revision:
            raise HTTPException(409, "正文在生成建议后已修改，请比较后重新生成，避免覆盖新版本。")
        if data.get('source_context_signature'):
            from .workflow_runs import writing_context

            if fingerprint(writing_context(session, doc.id)) != data['source_context_signature']:
                raise HTTPException(
                    409, '背景、故事素材或项目要求已更新，请使用最新版资料重新生成建议。'
                )
        updated = {**doc.data}
        content = str(payload.get("content", data.get("content", "")))
        if len(content) > 150000:
            raise HTTPException(422, "正文过长。")
        if data["action"] == "feedback":
            raise HTTPException(422, "反馈不会直接替换正文。")
        if data["action"] == "outline":
            updated["outline"] = content
        elif data["action"] == "selection":
            start, end = data.get("selection_start"), data.get("selection_end")
            if (
                not isinstance(start, int)
                or not isinstance(end, int)
                or updated["content"][start:end] != data.get("selection")
            ):
                raise HTTPException(409, "选段已变化，请重新选择。")
            updated["content"] = updated["content"][:start] + content + updated["content"][end:]
        else:
            updated["content"] = content
        updated["stale"] = False
        updated["stale_reason"] = ""
        change(session, doc, updated, doc.revision, reason="accepted_ai_suggestion")
        change(
            session,
            version,
            {**data, "content": content, "accepted": True, "accepted_at": now_iso()},
            reason="accepted",
        )
        session.commit()
        return dump(doc)

    @router.post("/runs")
    def start(payload: RunInput, background: BackgroundTasks, session=Depends(db)):
        writable(payload.data)
        if payload.kind in AI_KINDS - GUEST_AI_KINDS:
            auth()
        # Same request ID is idempotent even after other records change.
        if payload.request_id:
            prior = session.scalar(
                select(WorkflowRun).where(WorkflowRun.request_key == payload.request_id)
            )
            if prior:
                if prior.payload.get("data") != payload.data or prior.kind != payload.kind:
                    raise HTTPException(409, "请求标识已用于其他输入。")
                return run_json(prior)
        if payload.kind in GUEST_AI_KINDS and not current_identity.get().get("user_id"):
            used_today = sum(
                1
                for r in session.scalars(select(WorkflowRun))
                if r.kind in GUEST_AI_KINDS
                and r.created_at[:10] == now_iso()[:10]
                and r.status != "interrupted"
            )
            if used_today >= 30:
                raise HTTPException(
                    429, "今日访客 AI 体验次数已用完；项目库、选校表和已保存资料仍可使用。"
                )
        data = copy.deepcopy(payload.data)
        writing_chat = payload.kind == 'write' and data.get('action') == 'chat'
        if writing_chat:
            conv = get(session, data.get('conversation_id'), 'conversation')
            if conv.data.get('role') != 'teacher':
                raise HTTPException(422, '请选择文书写作对话。')
            scope = conv.data.get('scope', {})
            if scope.get('type') == 'document':
                if data.get('document_id') not in (None, scope.get('id')):
                    raise HTTPException(422, '对话与文档不匹配。')
                data['document_id'] = scope['id']
        if payload.kind == 'coordinate':
            if not queued_mode() or os.getenv('ICOMPASS_RESEARCH_ENGINE', 'harness') != 'harness':
                raise HTTPException(422, '协作流程需要启用 Harness 和独立任务队列。')
            from .agents.coordinator import validate_scope

            try:
                data = validate_scope(session, data)
            except ValueError as e:
                raise HTTPException(422, str(e)[:300])
            for active in session.scalars(
                select(WorkflowRun).where(WorkflowRun.status.in_(['queued', 'running', 'waiting']))
            ):
                if (
                    active.kind == 'research'
                    and active.payload.get('data', {}).get('program_id') in data['program_ids']
                ):
                    raise HTTPException(409, '所选项目已有研究在进行，请等待完成后再开始协作流程。')
                if active.kind == 'coordinate' and set(
                    active.payload.get('data', {}).get('program_ids', [])
                ) & set(data['program_ids']):
                    raise HTTPException(409, '所选项目已有协作任务在进行。')
        if payload.kind == "parse":
            get(session, data.get("file_id"), "file")
        if payload.kind == "research":
            program = get(session, data.get("program_id"), "program")
            if program.data.get("domain_status", "needs_review") == "needs_review":
                raise HTTPException(422, "请先在项目详情确认学校官方域名，再研究招生事实。")
            if any(
                r.kind == 'coordinate'
                and program.id in r.payload.get('data', {}).get('program_ids', [])
                for r in session.scalars(
                    select(WorkflowRun).where(
                        WorkflowRun.status.in_(['queued', 'running', 'waiting'])
                    )
                )
            ):
                raise HTTPException(409, '该项目已由协作流程安排研究，请等待或先停止该流程。')
        if payload.kind in {"write", "export"} and (not writing_chat or data.get('document_id')):
            doc = get(session, data.get("document_id"), "document")
            if data.get("action") == "selection":
                start, end = data.get("selection_start"), data.get("selection_end")
                if (
                    not isinstance(start, int)
                    or not isinstance(end, int)
                    or not 0 <= start < end <= len(doc.data["content"])
                    or doc.data["content"][start:end] != data.get("selection")
                ):
                    raise HTTPException(422, "请选择当前正文中的有效片段。")
        if payload.kind == "contact":
            get(session, data.get("recommender_id"), "recommender")
        if payload.kind == "advisor" or writing_chat:
            conv = get(session, data.get("conversation_id"), "conversation")
            if conv.data.get('role') == 'teacher':
                auth()
            text = str(data.get("text", "")).strip()
            if not 1 <= len(text) <= 15000:
                raise HTTPException(422, "请输入 1–15000 字符。")
            if any(
                r.kind in {"advisor", "write"}
                and r.status in {"queued", "running"}
                and r.payload.get("data", {}).get("conversation_id") == conv.id
                for r in session.scalars(select(WorkflowRun))
            ):
                raise HTTPException(429, "顾问仍在处理上一条消息，请等待或停止后再发送。")
        if payload.kind in {"discover", "recommend"}:
            n = data.get("n", 8)
            if not isinstance(n, int) or not 1 <= n <= 100:
                raise HTTPException(422, "数量需为 1–100。")
        pending = list(
            session.scalars(
                select(WorkflowRun).where(
                    WorkflowRun.status.in_(["queued", "running", "waiting"]),
                    WorkflowRun.id.not_in(select(AgentTask.run_id)),
                )
            )
        )
        if len(pending) >= 4:
            raise HTTPException(429, "已有四项操作正在处理，请等待完成后再试。")
        signature = fingerprint(
            {
                "kind": payload.kind,
                **({'interface_language': 'en'} if current_language.get() == 'en' else {}),
                "data": data,
                "preferences_revision": get(session, "preferences", "preferences").revision,
                "background": state_data(session)["standard_profile"],
                "records": [
                    [r.id, r.revision]
                    for r in records(session)
                    if r.kind not in {"message", "source", "journey", "document_version", "export"}
                ],
            }
        )
        prior = (
            session.scalar(
                select(WorkflowRun)
                .where(
                    WorkflowRun.fingerprint == signature,
                    WorkflowRun.status.in_(["queued", "running", "succeeded"]),
                )
                .order_by(WorkflowRun.created_at.desc())
            )
            if not writing_chat
            and payload.kind
            not in {"advisor", "parse", "export", "discover", "research", "coordinate"}
            else None
        )
        if prior:
            return run_json(prior)
        if payload.kind == "advisor" or writing_chat:
            create(
                session,
                "message",
                {
                    "conversation_id": data["conversation_id"],
                    "role": "user",
                    "content": data["text"],
                },
            )
            change(session, conv, {**conv.data, "draft": ""}, reason="message_sent")
        run = WorkflowRun(
            kind=payload.kind,
            request_key=payload.request_id,
            fingerprint=signature,
            payload={
                "data": data,
                "interface_language": current_language.get(),
                "request_id": payload.request_id,
                "input_signature": signature,
                "input_versions": {
                    r.id: r.revision
                    for r in records(session)
                    if r.kind
                    in {
                        "preferences",
                        "program",
                        "intake",
                        "experience",
                        "education",
                        "exam",
                        "candidate",
                        "application",
                        "material",
                        "document",
                        "document_requirement",
                        "recommender",
                    }
                },
                "profile_signature": fingerprint(state_data(session)["standard_profile"]),
            },
            status="queued",
            events=[{"at": now_iso(), "text": "请求已保存，等待执行。"}],
        )
        session.add(run)
        if payload.kind == 'write':
            run.payload = {**run.payload, 'runtime_version': 1}
        try:
            session.flush()
            if queued_mode():
                enqueue(session, run.id)
            session.commit()
        except IntegrityError:
            session.rollback()
            prior = session.scalar(
                select(WorkflowRun).where(WorkflowRun.request_key == payload.request_id)
            )
            if prior and prior.kind == payload.kind and prior.payload.get("data") == payload.data:
                return run_json(prior)
            raise HTTPException(409, "请求已变化，请刷新后重试。")
        bound = sessionmaker(bind=session.bind, expire_on_commit=False, info={"catalog": catalog})
        if not queued_mode():
            background.add_task(execute_run, run.id, bound)
        return run_json(run)

    @router.get("/runs/{rid}")
    def read_run(rid: str, session=Depends(db)):
        row = session.get(WorkflowRun, rid)
        if not row:
            raise HTTPException(404, "找不到操作记录。")
        return run_json(row)

    @router.post("/runs/{rid}/retry")
    def retry(
        rid: str, background: BackgroundTasks, payload: dict | None = None, session=Depends(db)
    ):
        row = session.get(WorkflowRun, rid)
        if not row:
            raise HTTPException(404, "找不到操作记录。")
        if session.get(AgentTask, rid):
            raise HTTPException(409, '请重试所属的协调任务，以保持任务依赖一致。')
        if row.kind in AI_KINDS - GUEST_AI_KINDS:
            auth()
        if row.status not in {"failed", "interrupted", "needs_input", "partial"}:
            raise HTTPException(409, "当前状态不能重试。")
        from .agent_runtime.models import RunCheckpoint

        if row.kind == 'coordinate':
            if not queued_mode():
                raise HTTPException(422, '请启用独立队列后恢复协作流程。')
            from .agents.coordinator import retry_graph

            retry_graph(session, rid)
        checkpoint = session.get(RunCheckpoint, rid)
        completed_without_commit = (
            checkpoint
            and checkpoint.state.get('runtime', {}).get('finished_outcome')
            and not checkpoint.state.get('result')
            and row.status in {'failed', 'needs_input'}
        )
        if checkpoint and (
            (payload or {}).get('restart') is True
            or row.status == 'partial'
            or completed_without_commit
        ):
            session.delete(checkpoint)
        prior = {
            "status": row.status,
            "result": row.result,
            "usage": row.usage,
            "error": row.error,
            "input_versions": row.payload.get("input_versions", {}),
        }
        row.payload = {
            **row.payload,
            "attempts": [*row.payload.get("attempts", []), prior][-8:],
            "input_versions": {
                r.id: r.revision
                for r in records(session)
                if r.kind
                in {
                    "preferences",
                    "program",
                    "intake",
                    "experience",
                    "education",
                    "exam",
                    "candidate",
                    "application",
                    "material",
                    "document",
                    "document_requirement",
                    "recommender",
                }
            },
            "profile_signature": fingerprint(state_data(session)["standard_profile"]),
        }
        row.status = "queued"
        row.error = None
        row.updated_at = now_iso()
        if queued_mode():
            enqueue(session, row.id)
        session.commit()
        if not queued_mode():
            background.add_task(
                execute_run,
                row.id,
                sessionmaker(bind=session.bind, expire_on_commit=False, info={"catalog": catalog}),
            )
        return run_json(row)

    @router.get('/runs/{rid}/execution')
    def execution(rid: str, session=Depends(db)):
        from .workflow_models import QueueJob
        from .agent_runtime.models import RunCheckpoint

        run = session.get(WorkflowRun, rid)
        if not run:
            raise HTTPException(404, '找不到操作记录。')
        job = session.get(QueueJob, rid)
        checkpoint = session.get(RunCheckpoint, rid)
        saved = checkpoint.state if checkpoint else {}
        from .task_queue import resumable

        return {
            'run_id': rid,
            'delivery': {
                'status': job.status,
                'attempts': job.attempts,
                'lease_until': job.lease_until,
            }
            if job
            else None,
            'checkpoint': {
                'updated_at': checkpoint.updated_at,
                'page_count': len(saved.get('page_ids', [])),
                'steps': saved.get('runtime', {}).get('steps', 0),
                'model_calls': saved.get('runtime', {}).get('model_calls', 0),
                'committed': bool(saved.get('result') or saved.get('receipt')),
            }
            if checkpoint
            else None,
            'checkpoint_resume_supported': resumable(run),
            'automatic_resume': bool(
                job and job.status in {'ready', 'leased', 'waiting', 'blocked'} and resumable(run)
            ),
        }

    @router.get('/runs/{rid}/graph')
    def graph(rid: str, session=Depends(db)):
        row = session.get(WorkflowRun, rid)
        if not row or row.kind != 'coordinate':
            raise HTTPException(404, '找不到协调任务。')
        from .agents.coordinator import graph_json

        return {'run_id': rid, 'status': row.status, 'tasks': graph_json(session, rid)}

    @router.get('/runs/{rid}/trace')
    def runtime_trace(rid: str, session=Depends(db)):
        from .agent_runtime.models import RuntimeTrace

        run = session.get(WorkflowRun, rid)
        if not run:
            raise HTTPException(404, '找不到操作记录。')
        rows = session.scalars(
            select(RuntimeTrace).where(RuntimeTrace.run_id == rid).order_by(RuntimeTrace.sequence)
        )
        return {
            'run_id': rid,
            'engine': 'skill-harness-v1'
            if run.kind in {'research', 'selection', 'application', 'write'}
            else 'workflow-context-v1',
            'events': [
                {
                    'sequence': r.sequence,
                    'event': r.event,
                    'data': r.data,
                    'created_at': r.created_at,
                }
                for r in rows
            ],
        }

    @router.post("/runs/{rid}/stop")
    def stop(rid: str, session=Depends(db)):
        from .workflow_runs import RUN_TASKS

        row = session.get(WorkflowRun, rid)
        if not row:
            raise HTTPException(404, "找不到操作记录。")
        if session.get(AgentTask, rid):
            raise HTTPException(409, '请停止所属的协调任务，以一并停止依赖任务。')
        if row.status not in {"queued", "running", "waiting"}:
            raise HTTPException(409, "操作已经结束。")
        row.status = "interrupted"
        row.error = "已请求停止操作；已保存资料保留。"
        row.updated_at = now_iso()
        cancel(session, rid)
        if row.kind == 'coordinate':
            from .agents.coordinator import stop_graph

            stop_graph(session, rid)
        session.commit()
        task = RUN_TASKS.get(rid)
        if task:
            task.get_loop().call_soon_threadsafe(task.cancel)
        return run_json(row)

    return router
