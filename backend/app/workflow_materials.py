"""Actionable, deduplicated application materials; public facts are never invented."""

import hashlib
import re
from datetime import datetime, timezone, timedelta
from .workflow_store import get, records

RULES = [
    (
        "language",
        r"托福|雅思|多邻国|语言(?:考试|成绩|能力)|英语(?:能力|成绩|水平)|TOEFL|IELTS|Duolingo|English.{0,18}(?:proficiency|test|language)",
    ),
    (
        "standardized_tests",
        r"(?<![A-Za-z])GRE(?![A-Za-z])|(?<![A-Za-z])GMAT(?![A-Za-z])|标准化考试",
    ),
    ("recommendations", r"推荐信|推荐人|references?|referees?|recommendation(?:s| letters?)?"),
    (
        "sop",
        r"(?<![A-Za-z])SOP(?![A-Za-z])|statement of purpose|目的陈述|目的声明|动机信|letter of intent|意向信|意向书",
    ),
    (
        "ps",
        r"(?<![A-Za-z])PS(?![A-Za-z])|personal (?:statement|interest)|statement of (?:interest|intent)|个人陈述|兴趣陈述",
    ),
    ("cv", r"(?<![A-Za-z])CV(?![A-Za-z])|curriculum vitae|r[eé]sum[eé]|简历"),
    ("transcripts", r"transcripts?|成绩单|学业成绩单"),
    ("degree_certificate", r"degree certificate|毕业证|学位证"),
    ("credential_evaluation", r"\bWES\b|credential evaluation|成绩认证|学历认证"),
    ("portfolio", r"portfolio|作品集"),
    ("writing_sample", r"writing sample|写作样本|写作范例"),
    ("interview", r"interview|面试|video (?:response|assessment)|视频(?:回答|录制|测评)|笔试|测评"),
]
LABELS = {
    "language": "语言成绩（托福 / 雅思等）",
    "standardized_tests": "GRE / GMAT",
    "recommendations": "推荐信",
    "sop": "目的陈述（SOP）",
    "ps": "个人陈述（PS）",
    "cv": "简历（CV）",
    "transcripts": "成绩单",
    "degree_certificate": "学位 / 毕业证明",
    "credential_evaluation": "成绩认证",
    "portfolio": "作品集",
    "writing_sample": "写作样本",
    "interview": "面试 / 视频测评",
}
FIELD_GROUPS = {
    k: k
    for k in (
        "language",
        "standardized_tests",
        "recommendations",
        "transcripts",
        "credential_evaluation",
        "interview",
    )
}
PLACEHOLDER = r"^\s*(?:Conditional language-testing policy|Conflicting .*wording|未知|待确认|暂无|未提供|未找到)|review the official details|check the admissions policy"


def plain(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return "；".join(plain(v) for v in value)
    if isinstance(value, dict):
        return "；".join(str(k) + "：" + plain(v) for k, v in value.items())
    return str(value).strip()


def kinds(text):
    return [key for key, pattern in RULES if re.search(pattern, text, re.I)]


def token(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def not_requested(text, key=None):
    # Resolve polarity only within this material's clauses. "CV required; GRE
    # not required" must not erase the CV, regardless of its record title.
    if key:
        chunks = re.split(
            r"[；;\n。]|(?<=[A-Za-z])[.!?](?:\s+|$)|[,，]\s*(?:but\s+)?"
            r"|\b(?:but|and)\s+(?=(?:GRE|GMAT|CV|SOP|transcripts?)\b.{0,20}(?:is|are|must))",
            text,
            flags=re.I,
        )
        relevant = [chunk for chunk in chunks if key in kinds(chunk)]
        if not relevant and not kinds(text):
            relevant = [text]  # The record title supplies the only subject.
        if not relevant:
            return False
        # A mixed-subject clause is not sufficient evidence to remove this item.
        return all(len(kinds(chunk)) <= 1 and not_requested(chunk) for chunk in relevant)
    # Conditional waivers do not cancel a generally required/recommended exam.
    if re.search(
        r"(?:\bif\b|\bunless\b|\bapplicants who\b|在读|毕业生|对于|若|如果|可豁免|可免|不适用)",
        text,
        re.I,
    ):
        return False
    return bool(
        re.search(
            r"(?:不需要|无需|不要求|不接受|不收取|不用提交).{0,25}(?:GRE|GMAT|推荐信|成绩单|CV|SOP)|(?:GRE|GMAT|推荐信|成绩单|CV|SOP).{0,35}(?:不需要|无需提交|不要求|不接受)|not (?:required|accepted)|do(?:es)? not require|no .{0,20}(?:required|accepted)",
            text,
            re.I,
        )
    )


def build_items(program, documents):
    groups = {}
    resolved = set()

    def add(key, text, necessity, alias, priority=2, title="", whole=True):
        text = plain(text)
        if not text or re.search(PLACEHOLDER, text, re.I):
            return
        resolved.add(key)
        if necessity == "not_accepted" or not_requested(text, key):
            return
        group = groups.setdefault(
            key,
            {
                "id": "material:" + key,
                "title": LABELS.get(key, title or "补充文书"),
                "parts": [],
                "members": [],
                "aliases": [],
                "necessities": [],
                "main_necessities": [],
            },
        )
        if alias not in group["members"]:
            group["members"].append(alias)
        if whole and alias not in group["aliases"]:
            group["aliases"].append(alias)
        group["parts"].append((priority, text))
        group["necessities"].append(necessity)
        if whole and necessity != "unknown":
            group["main_necessities"].append(necessity)

    def ingest(title, text, necessity, alias, priority=2, forced=None):
        title = plain(title)
        text = plain(text)
        keys = [forced] if forced else kinds(title)
        if not keys:
            keys = kinds(text)
        if not keys:
            return
        if len(keys) == 1:
            whole = priority != 2 or not re.search(
                r"时效|有效期|豁免|at home|上限|版本|单项|送分|validity|waiver|maximum", title, re.I
            )
            add(keys[0], text or title, necessity, alias, priority, title, whole)
            return
        # Split document bundles into independently checkable materials.
        chunks = re.split(r"[；;\n、]+", text)
        if len(chunks) == 1:
            chunks = re.split(
                r",\s*|，|\band\b(?=.{0,18}(?:SOP|CV|transcript|recommendation))", text, flags=re.I
            )
        for key in keys:
            relevant = [part.strip() for part in chunks if key in kinds(part)]
            if relevant:
                add(key, "；".join(relevant), necessity, alias, priority, title, True)

    for req in program.get("requirements", []):
        # Mentioning a transcript in a prerequisite rule does not make it a document task.
        if req.get("category") in {
            "prerequisite",
            "academic",
            "gpa",
            "eligibility",
            "curriculum",
            "duration",
            "deadline",
            "cost",
        } and not kinds(req.get("title", "")):
            continue
        ingest(
            req.get("title", ""),
            req.get("text", ""),
            req.get("necessity", "unknown"),
            "requirement:" + req["id"],
            2,
        )
    for key, cell in {**program.get("fields", {}), **program.get("manual_checks", {})}.items():
        if key in FIELD_GROUPS:
            ingest("", cell.get("value"), "unknown", "field:" + key, 1, FIELD_GROUPS[key])
        elif key == "documents":
            ingest("申请文书", cell.get("value"), "unknown", "field:documents", 1)
    for doc in documents:
        data = doc["data"]
        typ = data.get("type", "")
        forced = {
            "SOP": "sop",
            "PS": "ps",
            "CV": "cv",
            "academic_letter": "recommendations",
            "professional_letter": "recommendations",
            "letter_of_intent": "sop",
            "statement_of_purpose": "sop",
            "resume": "cv",
            "transcripts": "transcripts",
            "degree_certificate": "degree_certificate",
            "recommendations": "recommendations",
        }.get(typ)
        parts = [data.get("prompt", "")]
        if data.get("limit"):
            unit = data.get("unit")
            number = str(data["limit"])
            names = {1: "one|一", 2: "two|二|两", 3: "three|三", 4: "four|四", 5: "five|五"}
            units = {
                "pages": r"页|pages?",
                "words": r"词|words?",
                "characters": r"字符|characters?",
            }
            already_stated = re.search(
                r"(?<![A-Za-z0-9])(?:"
                + number
                + "|"
                + names.get(data["limit"], number)
                + r")\s*(?:"
                + units.get(unit, "(?!)")
                + r")",
                plain(data.get("prompt", "")),
                re.I,
            )
            if not already_stated:
                parts.append(
                    number
                    + " "
                    + {"words": "词", "characters": "字符", "pages": "页"}.get(unit, "")
                )
        parts.extend([data.get("format", ""), data.get("language", "")])
        text = "；".join(x for x in parts if x)
        if not forced and not kinds(data.get("title", "")):
            forced = (
                "essay_"
                + hashlib.sha256(
                    (data.get("title", "") + data.get("prompt", "")).encode()
                ).hexdigest()[:12]
            )
        ingest(
            data.get("title", ""),
            text or data.get("title", ""),
            data.get("necessity", "unknown"),
            "document:" + doc["id"],
            3,
            forced,
        )
    items = []
    for key, g in groups.items():
        if key == 'degree_certificate':
            continue
        # Structured requirements replace their aggregate field summary; detailed essay prompts win.
        highest = max(p for p, _ in g["parts"])
        selected = (
            [text for priority, text in g["parts"] if priority >= 2]
            if highest >= 2
            else [text for _, text in g["parts"]]
        )
        if key == "recommendations" and not re.search(
            r"(?:[1-9一二三四五六七八九两]\s*(?:封|位)|(?:one|two|three|four|five|[1-9])\s+(?:letters?|references?|recommendations?))",
            "；".join(selected),
            re.I,
        ):
            selected = [text for priority, text in g["parts"] if priority == 1] + selected
        kept = []
        for text in selected:
            if not any(token(text) == token(old) or token(text) in token(old) for old in kept):
                kept = [old for old in kept if token(old) not in token(text)] + [text]
        declarations = g["main_necessities"] or g["necessities"]
        necessity = (
            "required"
            if "required" in declarations
            else "conditional"
            if "conditional" in declarations
            else "recommended"
            if "recommended" in declarations
            else "optional"
            if "optional" in declarations
            else "unknown"
        )
        # A field explicitly saying 'not required' suppresses an otherwise empty exam group.
        if key == "standardized_tests" and not any(
            re.search(r"强烈建议|建议提交|strongly recommended|required|必须|须提交", text, re.I)
            and not not_requested(text)
            for _, text in g["parts"]
        ):
            raw = (
                program.get("manual_checks", {})
                .get(key, program.get("fields", {}).get(key, {}))
                .get("value", "")
            )
            if not_requested(plain(raw)):
                continue
        items.append(
            {
                "id": g["id"],
                "title": g["title"],
                "text": "；".join(kept),
                "necessity": necessity,
                "legacy_ids": g["aliases"],
                "member_ids": g["members"],
            }
        )
    order = list(LABELS)
    items.sort(
        key=lambda r: (
            order.index(r["id"].split(":", 1)[1])
            if r["id"].split(":", 1)[1] in order
            else len(order),
            r["title"],
        )
    )
    return items, resolved


def material_state(session, app):
    program = get(session, app.data["program_id"], "program")
    docs = []
    for doc in records(session, "document_requirement"):
        d = doc.data
        if d.get("application_id") != app.id and (
            d.get("application_id") or d.get("program_id") != program.id
        ):
            continue
        if (
            d.get("intake_id")
            and app.data.get("intake_id")
            and d["intake_id"] != app.data["intake_id"]
        ):
            continue
        docs.append({"id": doc.id, "data": d})
    items, resolved = build_items(program.data, docs)
    completed = completed_ids(items, app.data.get("tracking", {}).get("completed_requirements", []))
    checked = program.data.get("catalog_info", {}).get("materials_checked_at")
    recent = False
    try:
        recent = datetime.fromisoformat(checked) > datetime.now(timezone.utc) - timedelta(days=7)
    except (ValueError, TypeError):
        pass
    core = {"recommendations", "cv", "transcripts"}
    enough = core <= resolved and bool({"sop", "ps"} & resolved)
    return {
        "items": items,
        "completed_ids": completed,
        "needs_research": not enough and not recent,
        "program_id": program.id,
    }


def completed_ids(items, stored):
    saved = set(stored)
    return [
        item["id"]
        for item in items
        if item["id"] in saved
        or bool(saved & set(item.get("legacy_ids", [])))
        or (bool(item.get("member_ids")) and set(item["member_ids"]) <= saved)
    ]


def requirement_items(session, app):
    return material_state(session, app)["items"]
