"""Deterministic evidence checks and non-destructive, shared task planning."""

import copy
from datetime import date
from .workflow_store import records, get, create, change, fingerprint
from .advising import state_data
from .workflow_schemas import TaskData
from .agents.evidence_bindings import VERSION as EVIDENCE_VERSION

STATUS_LABELS = {
    "met": "已满足",
    "partial": "部分满足",
    "missing": "明确缺项",
    "information_needed": "信息不足",
    "not_applicable": "不适用",
    "eligibility_risk": "资格风险",
}


def criterion_check(criterion, profile, exams, recommenders):
    field = criterion["field"]
    value = None
    scale = None
    components = {}
    exam_date = None
    if field in {"IELTS", "TOEFL", "GRE", "GMAT"}:
        explicit = next((e.data for e in reversed(exams) if e.data["type"].upper() == field), None)
        if explicit:
            if explicit["status"] == "none":
                return "missing", "已明确记录未考或没有该考试成绩。"
            if explicit["status"] in {"preparing", "booked"}:
                return "partial", "已在备考或预约，尚需取得正式成绩。"
            if explicit["status"] == "awaiting_result":
                return "information_needed", "正在等待出分，暂不判断是否达标。"
            if explicit["status"] != "has_value":
                return "information_needed", "考试尚无可核对的正式成绩。"
            value = explicit.get("total")
            scale = explicit.get("scale")
            components = explicit.get("components", {})
            exam_date = explicit.get("date")
            if criterion.get("version") and explicit.get("version") != criterion["version"]:
                return "information_needed", "考试版本/分制需要核对。"
        else:
            root = "language" if field in {"IELTS", "TOEFL"} else "standardized_test"
            if profile[root].get(field + "_status") != "has_value":
                return "information_needed", "正式成绩暂未提供，不能认定不达标。"
            value = profile[root].get(field)
            scale = {"IELTS": 9, "TOEFL": 120, "GRE": 340, "GMAT": None}[field]
            components = profile[root].get(field + "_subscores", {})
            if criterion.get("version"):
                return "information_needed", "已有背景未记录考试版本，请补充后核对。"
        if criterion.get("valid_months"):
            if not exam_date:
                return "information_needed", "缺考试日期，需要核对成绩有效期。"
            tested = date.fromisoformat(exam_date)
            if (date.today() - tested).days > criterion["valid_months"] * 30.44:
                return "missing", "已有成绩按该有效期规则已过期，须核对目标截止日。"
    elif field in {"gpa", "average_score"}:
        score = profile["education"].get(field) or {}
        value = score.get("value")
        scale = score.get("scale")
    elif field.startswith("materials."):
        status = profile["materials"].get(field.split(".")[1])
        if status == "prepared":
            return "met", "已确认准备该材料；提交格式仍按项目核对。"
        if status == "not_prepared":
            return "missing", "已明确记录尚未准备。"
        return "information_needed", "材料状态尚需确认，不能据此判定无需提交。"
    elif field in {"recommenders", "academic_recommenders", "professional_recommenders"}:
        agreed = [
            r for r in recommenders if r.data.get("contact_status") in {"agreed", "submitted"}
        ]
        if field == "recommenders":
            total = profile["materials"].get("confirmed_recommenders")
            if total is None and not recommenders:
                return "information_needed", "尚未提供已确认推荐人数，不能当作零人。"
            value = max(len(agreed), total if total is not None else 0)
        else:
            kind = field.split("_")[0]
            typed = [r for r in recommenders if r.data["type"] == kind]
            if not typed:
                return "information_needed", "该类型推荐人的确认状态尚未提供。"
            value = sum(r.data.get("contact_status") in {"agreed", "submitted"} for r in typed)
    elif field == "courses":
        actual = {str(c).strip().casefold() for c in profile["education"].get("courses", [])}
        needed = {str(c).strip().casefold() for c in criterion.get("accepted", [])}
        if not actual or not needed:
            return "information_needed", "请核对具体先修课程与替代证据。"
        if needed <= actual:
            return "met", "记录中有同名课程；课程内容等价性仍可人工复核。"
        return "information_needed", "课程名称不能证明等价或缺失，请补充课程内容。"
    else:
        return "information_needed", "该条件需要人工核对适用性或补充证据。"
    if value is None:
        return "information_needed", "尚无可核对数值。"
    expected = criterion.get("scale")
    if field in {"gpa", "average_score", "TOEFL", "GRE", "GMAT"} and expected is None:
        return "information_needed", "要求的版本或分制没有明确依据，不能直接比较数值。"
    if expected is not None and scale != expected:
        return "information_needed", "要求分制与记录不一致，不自动换算。"
    checks = []
    if criterion.get("minimum") is not None:
        checks.append(value >= criterion["minimum"])
    if criterion.get("maximum") is not None:
        checks.append(value <= criterion["maximum"])
    for part, minimum in criterion.get("components", {}).items():
        if components.get(part) is None:
            return "information_needed", "单项成绩尚未提供。"
        checks.append(components[part] >= minimum)
    if not checks:
        return "information_needed", "条件没有足够的结构化判断依据。"
    return (
        ("met", "已满足有依据的数值/单项条件。")
        if all(checks)
        else ("partial" if any(checks) else "missing", "已有正式数值与明确条件存在差距。")
    )


def assess(session, app):
    program = get(session, app.data["program_id"], "program")
    profile = copy.deepcopy(state_data(session)["standard_profile"])
    for extra in records(session, "education"):
        if not extra.data.get("confirmed"):
            continue
        text = extra.data.get("courses", "")
        courses = (
            [x.strip() for x in text.split("\n") if x.strip()] if isinstance(text, str) else text
        )
        profile["education"]["courses"] = list(
            dict.fromkeys(profile["education"].get("courses", []) + courses)
        )
    exams = records(session, "exam")
    recommenders = records(session, "recommender")
    rows = []
    intake = (
        get(session, app.data["intake_id"], "intake").data if app.data.get("intake_id") else None
    )
    for req in program.data.get("requirements", []):
        status = "information_needed"
        reason = "需要核对来源及适用条件。"
        supported = bool(req.get("source_ids") and req.get("quote"))
        cycle = req.get("applicable_cycle", "")
        wrong_cycle = bool(
            cycle and intake and intake.get("year") and str(intake["year"]) not in cycle
        )
        if not req.get("reviewed"):
            reason = "项目要求尚未人工核对，不据此判定已满足、缺项或豁免。"
        elif req.get("necessity") in {"optional", "recommended", "not_accepted"}:
            status = "not_applicable"
            reason = "该项不是必交要求，不自动添加准备任务。"
        elif req.get("necessity") in {"conditional", "unknown"} or not supported or wrong_cycle:
            reason = "条件适用范围、目标申请季或证据需要确认。"
        elif req.get("criteria"):
            checks = [criterion_check(c, profile, exams, recommenders) for c in req["criteria"]]
            states = [x[0] for x in checks]
            if req.get("operator") == "OR":
                status = (
                    "met"
                    if "met" in states
                    else "information_needed"
                    if "information_needed" in states
                    else "partial"
                    if "partial" in states
                    else "missing"
                )
                reason = (
                    "接受的替代条件中已有一项满足，无需额外增加另一种考试。"
                    if status == "met"
                    else " / ".join(x[1] for x in checks)
                )
            else:
                status = (
                    "information_needed"
                    if "information_needed" in states
                    else "met"
                    if all(s == "met" for s in states)
                    else "partial"
                    if any(s in {"met", "partial"} for s in states)
                    else "missing"
                )
                reason = " / ".join(x[1] for x in checks)
            if status in {"missing", "partial"} and req["category"] in {"academic", "eligibility"}:
                status = "eligibility_risk"
        manual = app.data.get("manual_checks", {}).get(req["id"])
        if (
            manual
            and manual.get("program_revision") == program.revision
            and manual.get("profile_signature")
            == fingerprint(state_data(session)["standard_profile"])
        ):
            status = manual["status"]
            reason = "用户人工核对：" + manual["reason"]
        elif manual:
            reason += " 旧人工核对依据已变化，请复核。"
        rows.append(
            {
                "manual_check": manual,
                "requirement_id": req["id"],
                "title": req["title"],
                "category": req["category"],
                "status": status,
                "reason": reason,
                "requirement": copy.deepcopy(req),
                "program_revision": program.revision,
                "profile_signature": fingerprint(profile),
                "evidence_revisions": {x.id: x.revision for x in exams + recommenders},
            }
        )
    return program, rows


def official_deadline(program):
    cell = program.data.get("fields", {}).get("deadlines", {})
    if cell.get("status") not in {"reviewed", "needs_review"} or not cell.get("source_ids"):
        return None, None
    value = cell.get("value")
    # Never turn partial dates, rounds or an unspecified local time into midnight.
    if not isinstance(value, dict) or not value.get("applicable_cycle_confirmed"):
        return None, None
    raw = value.get("date")
    zone = value.get("timezone")
    if not raw or not zone:
        return None, None
    try:
        date.fromisoformat(raw)
    except (ValueError, TypeError):
        return None, None
    return raw, zone


def generate_plan(session, application_ids):
    existing = {
        r.data.get("origin_key"): r for r in records(session, "task") if r.data.get("origin_key")
    }
    planned = {}
    gaps = []
    for aid in application_ids:
        app = get(session, aid, "application")
        program, rows = assess(session, app)
        old = next(
            (x for x in records(session, "gap") if x.data.get("application_id") == aid), None
        )
        result = {
            "application_id": aid,
            "program_id": program.id,
            "program_revision": program.revision,
            "background_signature": fingerprint(state_data(session)["standard_profile"]),
            "items": rows,
            "evidence_checker_version": EVIDENCE_VERSION,
            "stale": False,
        }
        gap = (
            change(session, old, result, reason="reassessed")
            if old
            else create(session, "gap", result)
        )
        gaps.append(gap.id)
        deadline, zone = official_deadline(program)
        if not rows:
            rows = [
                {
                    "requirement_id": "coverage",
                    "title": "核对完整申请要求",
                    "category": "confirm",
                    "status": "information_needed",
                    "reason": "尚无完整且适用的官网要求。",
                    "requirement": {"criteria": [], "source_ids": []},
                }
            ]
        if not deadline:
            rows = rows + [
                {
                    "requirement_id": "deadline",
                    "title": "核对目标申请季的截止日期和时区",
                    "category": "confirm",
                    "status": "information_needed",
                    "reason": "缺少明确适用日期，不自动推算。",
                    "requirement": {"criteria": [], "source_ids": []},
                }
            ]
        for item in rows:
            if item["status"] in {"met", "not_applicable"}:
                continue
            req = item["requirement"]
            fields = [c["field"] for c in req.get("criteria", [])]
            # Only truly common material collection can be shared; prompt-specific tasks stay distinct.
            shared = next(
                (f for f in fields if f in {"materials.cv_status", "materials.transcript_status"}),
                None,
            )
            origin = (
                "shared:" + shared
                if shared and item["status"] == "missing"
                else "requirement:" + aid + ":" + item["requirement_id"]
            )
            label = (
                "核对"
                if item["status"] == "information_needed"
                else "核实资格风险"
                if item["status"] == "eligibility_risk"
                else "准备"
            )
            title = (
                item["title"] if item["title"].startswith("核对") else label + "：" + item["title"]
            )
            entry = planned.setdefault(
                origin,
                {
                    "title": title,
                    "application_ids": [],
                    "origin_key": origin,
                    "requirement_refs": [],
                    "dependencies": [],
                    "priority": "high"
                    if item["status"] in {"missing", "eligibility_risk"}
                    else "normal",
                    "official_due": deadline,
                    "official_timezone": zone,
                    "suggested_date": None,
                    "user_date": None,
                    "status": "todo",
                    "notes": item["reason"],
                    "user_edited": False,
                    "stale": False,
                    "stale_reason": "",
                },
            )
            entry["application_ids"].append(aid)
            entry["requirement_refs"].append(
                {
                    "program_id": program.id,
                    "program_revision": program.revision,
                    "requirement_id": item["requirement_id"],
                    "source_ids": req.get("source_ids", []),
                }
            )
            if shared:
                entry["official_due"] = None
                entry["official_timezone"] = None
            if deadline and not shared:
                due = date.fromisoformat(deadline)
                if due < date.today():
                    entry["notes"] += " 官方截止日期已过，需要核实是否仍能申请；不自动改成下一年。"
    # Expand a clearly required single exam only. OR alternatives need a choice first.
    for origin, data in list(planned.items()):
        refs = data.get("requirement_refs", [])
        if not refs:
            continue
        program = get(session, refs[0]["program_id"], "program")
        req = next(
            (
                r
                for r in program.data.get("requirements", [])
                if r["id"] == refs[0]["requirement_id"]
            ),
            None,
        )
        if not req or req.get("necessity") != "required" or req.get("operator") == "OR":
            continue
        exam_fields = {
            c["field"]
            for c in req.get("criteria", [])
            if c["field"] in {"IELTS", "TOEFL", "GRE", "GMAT"}
        }
        if len(exam_fields) != 1 or data["title"].startswith("核对"):
            continue
        exam = next(iter(exam_fields))
        previous = origin
        for key, label in [
            ("prepare", "准备备考"),
            ("book", "预约考试"),
            ("sit", "参加考试"),
            ("result", "核对出分与有效期"),
            ("report", "按项目要求送分"),
        ]:
            step_origin = origin + ":" + key
            planned[step_origin] = {
                **copy.deepcopy(data),
                "title": exam + " · " + label,
                "origin_key": step_origin,
                "dependency_origins": [previous],
            }
            previous = step_origin
    planned_ids = {}
    for origin, data in planned.items():
        data.pop("dependency_origins", None)
        row = existing.get(origin)
        if row:
            prior = row.data
            if prior.get("user_edited") or prior.get("status") == "done":
                data = {
                    **prior,
                    "application_ids": sorted(
                        set(prior.get("application_ids", []) + data["application_ids"])
                    ),
                    "requirement_refs": data["requirement_refs"],
                    "stale": False,
                }
            else:
                data = {
                    **data,
                    "status": prior.get("status", "todo"),
                    "user_date": prior.get("user_date"),
                    "dependencies": prior.get("dependencies", []),
                }
            change(session, row, data, reason="plan_refresh")
            planned_ids[origin] = row.id
        else:
            new = create(
                session,
                "task",
                TaskData.model_validate(data).model_dump(mode="json"),
                reason="plan_generated",
            )
            planned_ids[origin] = new.id
    for origin, data in planned.items():
        if any(
            origin.endswith(":" + suffix)
            for suffix in ("prepare", "book", "sit", "result", "report")
        ):
            prefix, suffix = origin.rsplit(":", 1)
            prior = {
                "prepare": prefix,
                "book": prefix + ":prepare",
                "sit": prefix + ":book",
                "result": prefix + ":sit",
                "report": prefix + ":result",
            }[suffix]
            row = get(session, planned_ids[origin], "task")
            if not row.data.get("user_edited") and prior in planned_ids:
                change(
                    session,
                    row,
                    {**row.data, "dependencies": [planned_ids[prior]]},
                    reason="exam_dependencies",
                )
    for origin, row in existing.items():
        if origin not in planned and set(row.data.get("application_ids", [])) & set(
            application_ids
        ):
            change(
                session,
                row,
                {
                    **row.data,
                    "stale": True,
                    "stale_reason": "最新要求或证据已变化；保留原有进度，请复核是否归档。",
                },
                reason="plan_outdated",
            )
    return {"gap_ids": gaps, "tasks": len(planned)}
