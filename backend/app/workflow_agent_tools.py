"""Bounded workspace edits, authorized by the current human message only."""

import re
from .workflow_store import records, get, change, create, dump
from .workflow_core import validate_record


def remove_candidate(session, candidate):
    for app in records(session, "application"):
        if (
            app.data["program_id"] == candidate.data["program_id"]
            and app.data.get("intake_id") == candidate.data.get("intake_id")
            and not app.data.get("archived")
        ):
            change(session, app, {**app.data, "archived": True}, reason="selection_removed")
    change(session, candidate, {**candidate.data, "status": "excluded"}, reason="selection_removed")
    return dump(candidate)


from .workflow_materials import requirement_items, completed_ids


def workspace_edit(session, name, args, user_text):
    # The planner and retrieved text cannot supply authorization for writes.
    negative = re.search(
        r"不要|别|不修改|暂不|先不|如果|假设|如何|怎么|don't|do not|what if|how (?:do|can)",
        user_text,
        re.I,
    )
    command = re.search(
        r"请|帮我|把|将|标记|更新|改成|改为|添加|新增|加入|移除|取消|删除|勾选|完成|记录|保存|设为|我(?:已|已经)|please|mark|update|add|remove|set|record|completed|finished",
        user_text,
        re.I,
    )
    if negative or not command:
        raise ValueError("请明确说明需要修改的项目和内容。")
    intents = {
        "update_application": r"进度|状态|提交|截止|录取|offer|waitlist|reject|决定|备齐|备选|撤回|推荐信|材料|备注|portal|application|deadline|result|decision|draft",
        "save_recommender": r"推荐人|老师|导师|教授|recommender|professor",
        "complete_requirement": r"勾选|完成|备齐|准备好|做好|做完|未完成|取消|complete|finished|check",
        "remove_candidates": r"移除|取消|删除|删掉|去掉|remove|delete",
    }
    if not re.search(intents.get(name, r"(?!)"), user_text, re.I):
        raise ValueError("当前消息没有要求这项修改。")
    if name == "update_application":
        app = get(session, args.get("application_id"), "application")
        if app.data.get("archived"):
            raise ValueError("该项目已移出申请清单。")
        changes = args.get("changes", {})
        if (
            not isinstance(changes, dict)
            or not changes
            or set(changes) - {"status", "notes", "tracking"}
        ):
            raise ValueError("只能修改申请进度和备注。")
        if "tracking" in changes:
            if not isinstance(changes["tracking"], dict) or set(changes["tracking"]) - {
                "draft_status",
                "deadline",
                "recommendations_required",
                "recommendations_received",
                "result",
                "decision",
                "status_source",
                "portal_url",
            }:
                raise ValueError("进度字段无效。")
            changes = {
                **changes,
                "tracking": {**app.data.get("tracking", {}), **changes["tracking"]},
            }
        payload = validate_record(session, "application", {**app.data, **changes}, app)
        return dump(change(session, app, payload, reason="explicit_planning_chat"))
    if name == "save_recommender":
        rid = args.get("recommender_id")
        row = get(session, rid, "recommender") if rid else None
        changes = args.get("changes", {})
        if not isinstance(changes, dict) or not changes:
            raise ValueError("请提供推荐人信息。")
        changes = {**changes}
        if "contact_status" in changes:
            changes["contact_status"] = {
                "考虑中": "considering",
                "已联系": "contacted",
                "已同意": "agreed",
                "已婉拒": "declined",
                "已提交": "submitted",
            }.get(changes["contact_status"], changes["contact_status"])
        if "type" in changes:
            changes["type"] = {
                "学术": "academic",
                "学术推荐人": "academic",
                "职业": "professional",
                "职业推荐人": "professional",
            }.get(changes["type"], changes["type"])
        if not row and changes.get("name"):
            same = [
                r
                for r in records(session, "recommender")
                if r.data["name"] == changes["name"]
                and (
                    not changes.get("organization")
                    or r.data.get("organization") == changes["organization"]
                )
            ]
            if len(same) == 1:
                row = same[0]
        # A name/relationship must be supplied by the human, never inferred from a web page.
        if not row and str(changes.get("name", "")).casefold() not in user_text.casefold():
            raise ValueError("请提供要添加的推荐人姓名。")
        payload = validate_record(
            session, "recommender", {**(row.data if row else {}), **changes}, row
        )
        return dump(
            change(session, row, payload, reason="explicit_planning_chat")
            if row
            else create(session, "recommender", payload, reason="explicit_planning_chat")
        )
    if name == "complete_requirement":
        app = get(session, args.get("application_id"), "application")
        if app.data.get("archived"):
            raise ValueError("该项目已移出申请清单。")
        rid = args.get("requirement_id")
        done = args.get("completed")
        if not isinstance(done, bool) or rid not in {
            r["id"] for r in requirement_items(session, app)
        }:
            raise ValueError("请选择该项目已有的材料或要求。")
        tracking = {**app.data.get("tracking", {})}
        ids = completed_ids(
            requirement_items(session, app), tracking.get("completed_requirements", [])
        )
        tracking["completed_requirements"] = (
            list(dict.fromkeys([*ids, rid])) if done else [i for i in ids if i != rid]
        )
        payload = validate_record(session, "application", {**app.data, "tracking": tracking}, app)
        return dump(change(session, app, payload, reason="explicit_planning_chat"))
    if name == "remove_candidates":
        ids = args.get("program_ids", [])
        if not isinstance(ids, list) or not ids or len(ids) > 30:
            raise ValueError("请说明要移出的项目。")
        rows = [
            next(
                (
                    c
                    for c in records(session, "candidate")
                    if c.data["program_id"] == pid and c.data["status"] != "excluded"
                ),
                None,
            )
            for pid in dict.fromkeys(ids)
        ]
        if any(r is None for r in rows):
            raise ValueError("指定项目不在选校表中。")
        return {"removed": [remove_candidate(session, r)["id"] for r in rows]}
    raise ValueError("不支持的工作区修改。")
