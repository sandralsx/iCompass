"""Durable operations; every event corresponds to real execution."""

import asyncio
import copy
import os
import re
import uuid
import traceback
from datetime import datetime, timezone
from sqlalchemy import select, func
from .workflow_models import WorkflowRun, WorkflowRecord as Record, WorkflowRevision
from .workflow_store import records, get, create, change, dump, fingerprint, mark_stale
from .workflow_core import file_root
from .workflow_schemas import (
    Preferences,
    Cell,
    Requirement,
    DocumentRequirementData,
)
from .workflow_ai import (
    model_json,
    AdvisorAction,
    AdvisorOutput,
    DiscoveryOutput,
    ResearchOutput,
    ExtractionOutput,
    WritingOutput,
    RecommendationOutput,
)
from .workflow_web import fetch_page, normalized
from .workflow_files import (
    extract_content,
    read_file,
    locate,
    ALLOWED_PATHS,
    path_get,
    build_docx,
    count_text,
)
from .workflow_catalog import GROUPS, UNIVERSITIES
from .advising import state_data, institution_domain
from .models import now_iso
from .agents.research import run_research
from .context.conversation import prepare_conversation, fit_context, merge_usage
from .agent_runtime.models import RuntimeTrace
from .task_queue import LeaseLost
from .resume_import import (
    normalize_resume_field,
    resume_field_conflict,
    resume_experiences,
    has_experience_section,
    merge_resume_experiences,
)

WORKER = uuid.uuid4().hex
LIMIT = asyncio.Semaphore(3)
ACTIVE = set()
RUN_TASKS = {}


def run_json(row):
    return {
        "id": row.id,
        "kind": row.kind,
        "status": row.status,
        "result": copy.deepcopy(row.result),
        "events": copy.deepcopy(row.events),
        "usage": copy.deepcopy(row.usage),
        "error": row.error,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
        "input": {
            k: v for k, v in row.payload.get("data", {}).items() if k not in {"text", "content"}
        },
    }


def event(session, run, text):
    run.events = [*run.events, {"at": now_iso(), "text": text}]
    run.updated_at = now_iso()
    session.commit()


def context_trace(session, data):
    """Use the existing workspace-scoped Trace API; never log message/prompt content."""
    run_id = data.get('_run_id')

    def emit(name, metadata):
        if not run_id or not session.get(WorkflowRun, run_id):
            return
        sequence = (
            session.scalar(
                select(func.max(RuntimeTrace.sequence)).where(RuntimeTrace.run_id == run_id)
            )
            or 0
        )
        session.add(RuntimeTrace(run_id=run_id, sequence=sequence + 1, event=name, data=metadata))
        session.commit()

    return emit


def confirmed_context(session, role, scope):
    profile = state_data(session)["standard_profile"]
    pref = session.get(Record, "preferences")
    permitted = []
    doc = get(session, scope["id"], "document") if scope.get("type") == "document" else None
    for row in records(session, "material"):
        d = row.data
        if d.get("hidden"):
            continue
        if role != 'teacher' and (not d.get('confirmed') or 'advisor' not in d.get('uses', [])):
            continue
        permitted.append(dump(row))
    experiences = [
        dump(r)
        for r in records(session, "experience")
        if role == 'teacher' or (r.data.get('confirmed') and 'advisor' in r.data.get('uses', []))
    ]
    if role == 'teacher' and doc:
        preferred_materials = set(doc.data.get('material_ids', []))
        preferred_experiences = set(doc.data.get('experience_ids', []))
        permitted.sort(key=lambda r: r['id'] not in preferred_materials)
        experiences.sort(key=lambda r: r['id'] not in preferred_experiences)
    pids = []
    if scope.get("type") == "program":
        pids = [scope["id"]]
    if scope.get("type") == "application":
        pids = [get(session, scope["id"], "application").data["program_id"]]
    if doc and doc.data.get("program_id"):
        pids = [doc.data["program_id"]]
    if scope.get("type") in {"shortlist", "workspace", "planning"}:
        pids = [
            r.data["program_id"]
            for r in records(session, "candidate")
            if r.data["status"] != "excluded"
        ]
    programs = [dump(get(session, pid, "program")) for pid in dict.fromkeys(pids)][:30]
    return {
        "confirmed_background": profile,
        "preferences": dump(pref) if pref else None,
        "confirmed_experiences": experiences,
        "permitted_materials": permitted,
        "programs": programs,
        "scope": scope,
        "document": dump(doc) if doc else None,
        "today": datetime.now(timezone.utc).date().isoformat(),
        "extra_education": [dump(x) for x in records(session, "education")],
        "exams": [dump(x) for x in records(session, "exam")],
    }


async def parse_operation(session, data):
    file = get(session, data["file_id"], "file")
    content = read_file(session, file)
    pages = await asyncio.to_thread(extract_content, content, file.data["extension"])
    if not any(page.get('text', '').strip() for page in pages):
        raise ValueError('没有提取到可读取文字，未调用模型；请检查文件或粘贴简历文字。')
    profile = state_data(session)["standard_profile"]
    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        output = {
            "fields": [],
            "experiences": [],
            "unknowns": ["模型未配置。文字已提取，可直接人工核对和补录，没有推断成没有经历。"],
        }
        usage = {}
        stop = "model_unavailable"
    else:
        output, usage, stop = await model_json(
            {
                "task": "Extract resume facts as proposals, never merge. Extract EVERY distinct project, research, internship, employment, competition and volunteer entry across ALL pages, even if education/scores are also present. Never replace a list of experiences with a general profile summary. fields entries: path (allowed below), value,quote exact from a page. experiences entries: title,type,organization,start,end,role,description,contribution,team_result,quote (exact original text). Unknown optional strings are empty strings. Do not infer GPA scale, score, dates or personal/team contribution. Keep unknowns and report unreadable/ambiguous sections.",
                "allowed_paths": sorted(ALLOWED_PATHS),
                "pages": pages,
            },
            ExtractionOutput,
        )
    fields = []
    for item in output["fields"]:
        if item.get("path") not in ALLOWED_PATHS:
            continue
        location = locate(pages, str(item.get("quote", "")))
        fields.append(
            {
                "path": item["path"],
                "value": normalize_resume_field(item["path"], item.get("value")),
                "existing": path_get(profile, item["path"]),
                "conflict": resume_field_conflict(
                    item["path"], path_get(profile, item["path"]), item.get("value")
                ),
                "source": {"file_id": file.id, **location},
            }
        )
    experiences, rejected = resume_experiences(output["experiences"], pages, file.id)
    first_count = len(experiences)
    review_attempted = False
    review_failed = False
    has_section = has_experience_section(pages)
    if (experiences or rejected or has_section) and stop != 'model_unavailable':
        # Review partial extraction too: one valid entry does not prove the rest
        # of a resume was read. This is one bounded audit, never an accuracy guarantee.
        review_attempted = True
        try:
            repaired, repair_usage, stop = await model_json(
                {
                    'task': 'Review the previous resume extraction for OMITTED experiences across ALL supplied pages. Return the complete experience list, including already extracted entries and any missing project, research, internship, work, competition or volunteer entry. A non-empty first pass does not establish coverage. Return fields: []; experiences entries: title,type,organization,start,end,role,description,contribution,team_result,quote (exact original text). Use empty strings for unknown optional text, not invented dates or contributions. Return unknowns for unreadable or ambiguous sections. Never invent an entry just to increase the count.',
                    'allowed_paths': [],
                    'pages': pages,
                    'already_extracted': experiences,
                },
                ExtractionOutput,
            )
        except ValueError as error:
            usage = merge_usage(usage, getattr(error, 'usage', {}))
            review_failed = True
            rejected.append("经历补充识别未完成，已保留本次其他信息，请稍后重试或根据原文补充。")
        else:
            usage = merge_usage(usage, repair_usage)
            reviewed, review_issues = resume_experiences(repaired['experiences'], pages, file.id)
            experiences = merge_resume_experiences(experiences, reviewed)
            rejected.extend(review_issues)
            output['unknowns'] = list(dict.fromkeys([*output['unknowns'], *repaired['unknowns']]))
            if not experiences:
                rejected.append(
                    '简历包含经历章节，但未识别出可填入的独立条目，请核对原文后补录或重试。'
                )
    extraction = create(
        session,
        "extraction",
        {
            "file_id": file.id,
            "profile_signature": fingerprint(profile),
            "pages": pages,
            "fields": fields,
            "experiences": experiences,
            "unknowns": list(dict.fromkeys([*output["unknowns"], *rejected])),
            "review": {
                'text_characters': sum(len(p['text']) for p in pages),
                'first_pass_experiences': first_count,
                'experience_review_attempted': review_attempted,
                'experience_review_failed': review_failed,
                'experience_count': len(experiences),
                'requires_user_review': True,
            },
            "merged": False,
        },
    )
    incomplete = review_failed or bool(rejected) or (has_section and not experiences)
    if stop != 'model_unavailable':
        stop = 'needs_input' if not (fields or experiences) else 'partial' if incomplete else stop
    return (
        {
            "extraction_id": extraction.id,
            "manual_review": incomplete or not bool(fields or experiences),
        },
        usage,
        stop,
    )


async def read_sources(session, urls, domain=None, maximum=5):
    found = []
    errors = []
    for url in list(dict.fromkeys(urls))[:maximum]:
        try:
            page = await fetch_page(url, allowed_domain=domain)
            source = create(
                session,
                "source",
                {
                    **page,
                    "observed_at": now_iso(),
                    "origin": "web",
                    "retrieved": True,
                    "domain": institution_domain(page["url"]),
                },
            )
            found.append(source)
            session.commit()
        except (ValueError, Exception) as error:
            # Details are bounded; no credentials or arbitrary response bodies are returned.
            errors.append(
                {
                    "url": str(url)[:2000],
                    "error": str(error)[:300]
                    if isinstance(error, ValueError)
                    else "网页读取失败，可稍后重试。",
                }
            )
    return found, errors


async def advisor_operation(session, data):
    conv = get(session, data["conversation_id"], "conversation")
    role = conv.data["role"]
    scope = conv.data["scope"]
    if role == 'teacher':
        return await writing_operation(
            session,
            {
                **data,
                'action': 'chat',
                'document_id': scope.get('id') if scope.get('type') == 'document' else None,
            },
        )
    context = confirmed_context(session, role, scope)
    context['agent'] = 'application_preparation' if scope.get('type') == 'planning' else 'research'
    history = [
        dump(r)
        for r in session.scalars(
            select(Record)
            .where(Record.kind == 'message', Record.data['conversation_id'].as_string() == conv.id)
            .order_by(Record.created_at, Record.id)
        )
    ]
    messages = history[-16:]
    trace = context_trace(session, data)
    context["available_tools"] = (
        [
            {
                "name": "search_web",
                "arguments": {
                    "program_id": "known workspace program ID",
                    "topic": "academic/language/tests/tuition/deadlines/materials/interview/curriculum/career/overview",
                    "community": "true to also search Xiaohongshu and Zhihu",
                },
            },
            {
                "name": "read_program",
                "arguments": {"program_id": "an existing workspace program ID"},
            },
            {
                "name": "discover_programs",
                "arguments": {
                    "n": "integer 1-30",
                    "university": "optional university name",
                    "query": "optional short subject keyword only, not the full user question or country names",
                },
            },
            {
                "name": "research_program",
                "arguments": {"program_id": "an existing workspace program ID"},
            },
            {
                "name": "rank_candidates",
                "arguments": {"n": "integer 1-100", "instructions": "user priorities"},
            },
            {
                "name": "add_candidates",
                "arguments": {
                    "program_ids": "array of existing program IDs explicitly requested by the user"
                },
            },
            {
                "name": "remove_candidates",
                "arguments": {
                    "program_ids": "existing program IDs explicitly requested for removal"
                },
            },
            {
                "name": "update_application",
                "arguments": {
                    "application_id": "existing ID",
                    "changes": "status: preparing/submitted/withdrawn/backup; notes; tracking: draft_status, deadline, recommendations_required, recommendations_received, result, decision, status_source, portal_url",
                },
            },
            {
                "name": "save_recommender",
                "arguments": {
                    "recommender_id": "existing ID for edits, omit for create",
                    "changes": "name, title, organization, email, relationship, duration, observations, notes, application_ids. type must be academic or professional. contact_status must be considering, contacted, agreed, declined or submitted. Only user-provided facts.",
                },
            },
            {
                "name": "complete_requirement",
                "arguments": {
                    "application_id": "existing ID",
                    "requirement_id": "ID from application_requirements",
                    "completed": "boolean",
                },
            },
        ]
        if role == "advisor"
        else []
    )
    from .workflow_agent_tools import requirement_items

    scope_programs = {p['id'] for p in context['programs']}
    narrow_scope = scope.get('type') in {'program', 'application', 'document'}
    context["applications"] = [
        dump(a)
        for a in records(session, "application")
        if role == 'advisor'
        and not a.data.get("archived")
        and (not narrow_scope or a.data.get('program_id') in scope_programs)
        and (scope.get('type') != 'application' or a.id == scope.get('id'))
    ]
    application_ids = {a['id'] for a in context['applications']}
    context["recommenders"] = [
        dump(r)
        for r in records(session, "recommender")
        if role == 'advisor'
        and (not narrow_scope or application_ids.intersection(r.data.get('application_ids', [])))
    ]
    context["application_requirements"] = {
        a["id"]: requirement_items(session, get(session, a["id"], "application"))
        for a in context["applications"]
    }
    context["known_programs"] = [
        {
            "program_id": p.id,
            "university": p.data["university"],
            "title": p.data["title"],
            "official_url": p.data["official_url"],
        }
        for p in records(session, "program")
        if role == 'advisor' and (not narrow_scope or p.id in scope_programs)
    ][:100]
    context["action_contract"] = (
        "For current requirements, unknown/待确认 fields and experience questions, use search_web for the appropriate program and topic. Set community=true for Xiaohongshu/Zhihu or experience comparisons. Cite actual returned URLs. Separate official requirements from community experience; login-blocked content stays unavailable. Never invent evidence. actions MUST use {name: <available tool name>, arguments: {...}}. Requests to recommend/find programs require discover_programs, not a promise or prose-only answer. Explicit add requests require add_candidates, only using known IDs. A mention/question alone does not authorize writes. Never invent actions or IDs. Explicit instructions to update application progress, add/edit recommenders, or check completed materials MUST execute the corresponding workspace tool. Use exact IDs from applications/recommenders/application_requirements. A question or hypothesis never authorizes a write. Never claim an edit succeeded unless the tool succeeded. Do not display internal tool names or logs."
    )
    context["recent_recommendations"] = next(
        (
            r["data"].get("programs", [])
            for r in reversed(messages)
            if r["data"]["role"] == "assistant" and r["data"].get("programs")
        ),
        [],
    )
    context.update(
        task="Research Agent: Open admissions advising. Propose directions cards (direction,background_link,study_content,careers,missing_foundations); proposed preference edits use Preferences schema. Ask at most 3 questions. Do not require a chosen major."
    )
    if role == "advisor" and scope.get("type") == "planning":
        context["task"] = (
            "Application planning workspace. For explicit instructions, edit existing applications, recommenders and requirement completion with the provided tools. Use known IDs and user-provided values. Recommenders are people, not program recommendations. Do not discover programs unless explicitly asked to find/recommend programs. A multi-part edit may use up to three actions."
        )
    context, memory, memory_usage = await prepare_conversation(
        context, history, conv.data.get('context_memory'), role=role, model=model_json, trace=trace
    )
    if memory_usage and data.get('_run_id'):
        running = session.get(WorkflowRun, data['_run_id'])
        if running:
            running.usage = merge_usage(running.usage, memory_usage)
            session.commit()
    context, stats = fit_context(context, AdvisorOutput)
    trace('context_prepared', {'phase': 'conversation', **stats})
    user_text = data.get("text", "")
    output, usage, stop = await model_json(context, AdvisorOutput, search=False)
    actions = []
    for raw in output.get("actions", []):
        try:
            actions.append(AdvisorAction.model_validate(raw).model_dump())
        except Exception:
            continue
    no_search = bool(re.search(r"不要联网|不搜索|do not search", user_text, re.I))
    add_explicit = bool(
        re.search(
            r"加入|添加|放进|放入|加到|加进|收藏|add.{0,30}(?:shortlist|list|table)|save.{0,20}(?:program|recommend)",
            user_text,
            re.I,
        )
    ) and not bool(re.search(r"不要|不加|暂不|先不|如果|假设|don't|do not", user_text, re.I))
    if re.search(r"推荐人|老师|导师|recommender", user_text, re.I) and not re.search(
        r"选校表|候选|收藏|shortlist", user_text, re.I
    ):
        add_explicit = False
    recent_items = []
    for old in reversed(messages):
        if old["data"]["role"] == "assistant" and old["data"].get("programs"):
            recent_items = old["data"]["programs"]
            break
    context["recent_recommendations"] = recent_items
    # Recommendation requests are an execution contract, even if a planner omits its command.
    wants_discovery = (
        bool(
            re.search(
                r"(?:推荐(?!人)|找|搜|发现|recommend(?!er)|find|search).{0,35}(?:项目|专业|硕士|program|master)|(?:项目|program).{0,25}(?:推荐(?!人)|recommend(?!er))",
                user_text,
                re.I,
            )
        )
        and not add_explicit
    )
    if (
        wants_discovery
        and not no_search
        and not any(a["name"] == "discover_programs" for a in actions)
    ):
        count = re.search(r"(?:推荐|找|搜|recommend|find)\s*(\d{1,2})", user_text, re.I)
        actions.insert(
            0,
            {
                "name": "discover_programs",
                "arguments": {"n": max(1, min(30, int(count.group(1)))) if count else 5},
            },
        )
    if wants_discovery:
        requested = re.search(r"(?:推荐|找|搜|recommend|find)\s*(\d{1,2})", user_text, re.I)
        for action in actions:
            if action['name'] == 'discover_programs':
                action['arguments']['n'] = (
                    max(1, min(30, int(requested.group(1))))
                    if requested
                    else min(8, int(action['arguments'].get('n') or 5))
                )
    if add_explicit and not any(a["name"] == "add_candidates" for a in actions):
        targets = []
        ordinal = re.search(r"第([一二三四五六七八九十]|\d+)个", user_text)
        if ordinal and recent_items:
            value = ordinal.group(1)
            idx = int(value) if value.isdigit() else "一二三四五六七八九十".index(value) + 1
            targets = [recent_items[idx - 1]["program_id"]] if idx <= len(recent_items) else []
        elif recent_items and re.search(r"全部|都加|这些|all|these", user_text, re.I):
            targets = [x["program_id"] for x in recent_items]
        else:
            targets = [
                p.id
                for p in records(session, "program")
                if p.data["title"].casefold() in user_text.casefold()
            ]
            if not targets and len(recent_items) == 1:
                targets = [recent_items[0]["program_id"]]
        if targets:
            actions.append({"name": "add_candidates", "arguments": {"program_ids": targets}})
    if (
        not no_search
        and not wants_discovery
        and not add_explicit
        and context['agent'] == 'research'
        and re.search(
            r'待确认|官网|要求|学费|费用|课程|小红书|知乎|截止|GRE|GMAT|托福|雅思|联网|搜索|search|requirement|tuition|deadline',
            user_text,
            re.I,
        )
        and not any(a['name'] == 'search_web' for a in actions)
    ):
        targets = [
            p
            for p in context['known_programs']
            if p['title'].casefold() in user_text.casefold()
            or p['university'].casefold() in user_text.casefold()
        ]
        if not targets and len(context['programs']) == 1:
            targets = [{'program_id': context['programs'][0]['id']}]
        if targets:
            actions.insert(
                0,
                {
                    'name': 'search_web',
                    'arguments': {
                        'program_id': targets[0]['program_id'],
                        'topic': 'overview',
                        'community': bool(re.search(r'小红书|知乎|经验|待确认', user_text)),
                    },
                },
            )
    tool_results = []
    program_items = []
    for action in actions[:3]:
        name = action["name"]
        args = action["arguments"]
        if data.get("_run_id"):
            running = session.get(WorkflowRun, data["_run_id"])
            if running:
                event(
                    session,
                    running,
                    {
                        "discover_programs": "顾问正在查找并核实项目官网",
                        "research_program": "顾问正在读取官网要求",
                        "add_candidates": "正在将指定项目加入选校表",
                        "rank_candidates": "正在比较当前选校项目",
                        "read_program": "正在读取项目资料 (read_program)",
                    }.get(name, "正在更新申请工作区"),
                )
        used = {}
        try:
            if name == 'search_web':
                if no_search:
                    continue
                from .research_chat import search_public_web

                target = get(session, args.get('program_id'), 'program')
                result = await search_public_web(
                    target.data,
                    args.get('topic', 'overview'),
                    community=bool(args.get('community')),
                )
            elif name == "read_program":
                result = dump(get(session, args.get("program_id"), "program"))
            elif name == "discover_programs":
                if no_search:
                    continue
                n = max(1, min(30, int(args.get("n") or 5)))
                result, used, _ = await discovery_operation(
                    session,
                    {
                        "n": n,
                        "university": str(args.get("university") or "")[:250],
                        "query": str(args.get("query") or "")[:500],
                        "strategy": "hybrid",
                        "_run_id": data.get("_run_id"),
                    },
                )
                program_items.extend(result.get("programs", []))
            elif name == "research_program":
                if no_search:
                    continue
                target = get(session, args.get("program_id"), "program")
                if target.data.get("domain_status") == "needs_review":
                    raise ValueError("项目学校官网身份尚未确认，请先核对来源。")
                result, used, _ = await research_operation(
                    session, {"program_id": target.id, "_run_id": data.get("_run_id")}
                )
                program_items.append(
                    {
                        "program_id": target.id,
                        "reason": "已读取官网资料，可在项目详情核对来源。",
                    }
                )
            elif name == "rank_candidates":
                result, used, _ = await recommendation_operation(
                    session,
                    {
                        "n": max(1, min(100, int(args.get("n") or 8))),
                        "instructions": str(args.get("instructions", ""))[:3000],
                    },
                )
                recommendation = session.get(Record, result.get("recommendation_id"))
                program_items.extend(
                    recommendation.data.get("items", [])
                    if recommendation
                    else result.get("items", [])
                )
            elif name == "add_candidates":
                if not add_explicit:
                    tool_results.append(
                        {
                            "tool": name,
                            "result": {"error": "用户尚未明确要求加入选校表，没有修改。"},
                        }
                    )
                    continue
                requested = args.get(
                    "program_ids", [args.get("program_id")] if args.get("program_id") else []
                )
                if not isinstance(requested, list):
                    raise ValueError("请明确要加入的项目。")
                targets = [get(session, pid, "program") for pid in dict.fromkeys(requested)][:30]
                if not targets:
                    raise ValueError("请说明要加入哪个项目，或说“把刚才推荐的全部加入选校表”。")
                added = []
                for target in targets:
                    candidate = next(
                        (
                            c
                            for c in records(session, "candidate")
                            if c.data["program_id"] == target.id
                        ),
                        None,
                    )
                    if candidate and candidate.data["status"] == "excluded":
                        change(
                            session,
                            candidate,
                            {**candidate.data, "status": "candidate"},
                            reason="explicit_chat_add",
                        )
                    elif not candidate:
                        from .workflow_schemas import CandidateData

                        create(
                            session,
                            "candidate",
                            CandidateData(
                                program_id=target.id, reason="用户通过顾问明确要求加入选校表"
                            ).model_dump(mode="json"),
                            reason="explicit_chat_add",
                        )
                    added.append(target.id)
                    program_items.append(
                        {"program_id": target.id, "reason": "已按你的指令加入选校表。"}
                    )
                session.commit()
                result = {"program_ids": added, "actual_count": len(added)}
            elif name in {
                "update_application",
                "save_recommender",
                "complete_requirement",
                "remove_candidates",
            }:
                from .workflow_agent_tools import workspace_edit

                with session.begin_nested():
                    result = workspace_edit(session, name, args, user_text)
                session.commit()
            else:
                continue
        except Exception as error:
            import logging

            logging.getLogger(__name__).exception("Advisor tool failed: %s", name)
            from fastapi import HTTPException
            from pydantic import ValidationError

            detail = (
                "填写内容格式不正确，请检查姓名、状态或数量。"
                if isinstance(error, ValidationError)
                else error.detail
                if isinstance(error, HTTPException)
                else str(error)
                if isinstance(error, ValueError)
                else "操作未完成，请重试。"
            )
            result = {"error": str(detail)[:500]}
        usage = {
            key: usage.get(key, 0) + used.get(key, 0)
            for key in set(usage) | set(used)
            if isinstance(usage.get(key, 0), (int, float))
            and isinstance(used.get(key, 0), (int, float))
        }
        tool_results.append({"tool": name, "result": result})
    if tool_results:
        context.update(
            tool_results=tool_results,
            task="For search results, answer using returned page text and Markdown links to actual URLs. Distinguish official school requirements from community experience, and explain missing information or blocked access. Community reports never change official requirements. Answer using actual completed tool results. actions MUST be empty. State what succeeded or the specific error and shortage. For successful workspace edits, describe only the changed user data in one short sentence. Never expose tool names, execution logs, or request IDs. A recommendation does not add anything to the shortlist; only add_candidates does. Do not print internal IDs. Program cards are rendered separately; avoid repeating their complete list in prose.",
        )
        try:
            tool_context, stats = fit_context(context, AdvisorOutput)
            trace('context_prepared', {'phase': 'after_tools', **stats})
            output, used, stop = await model_json(tool_context, AdvisorOutput, search=False)
            usage = {
                key: usage.get(key, 0) + used.get(key, 0)
                for key in set(usage) | set(used)
                if isinstance(usage.get(key, 0), (int, float))
                and isinstance(used.get(key, 0), (int, float))
            }
        except ValueError:
            output["reply"] = (
                ("请查看下方项目。" if program_items else "申请资料已更新。")
                if all(not t["result"].get("error") for t in tool_results)
                else "未能完成修改："
                + "；".join(
                    str(t["result"]["error"]) for t in tool_results if t["result"].get("error")
                )
            )
    elif add_explicit:
        output["reply"] = (
            "请说明要加入哪个项目，或说“把刚才推荐的全部加入选校表”。本轮没有更改选校表。"
        )
    unique_items = {
        x["program_id"]: {"program_id": x["program_id"], "reason": x.get("reason", "")}
        for x in program_items
        if x.get("program_id")
    }
    web_pages = [
        page
        for tool in tool_results
        if tool["tool"] == "search_web"
        for page in tool["result"].get("pages", [])
    ]
    if web_pages:
        output["reply"] += "\n\n参考来源：" + "；".join(
            "[" + p["title"].replace("]", "") + "](" + p["url"] + ")" for p in web_pages[:6]
        )
    source_rows, errors = (
        await read_sources(session, [s.get("url", "") for s in output["sources"]][:4])
        if output["sources"]
        else ([], [])
    )
    proposal = output.get("preference_proposal")
    if proposal:
        try:
            proposal = Preferences.model_validate(
                {**session.get(Record, "preferences").data, **proposal}
            ).model_dump(mode="json")
        except Exception:
            proposal = None
    message = {
        "content": output["reply"],
        "questions": output["questions"],
        "directions": output["directions"],
        "proposal": proposal,
        "preference_revision": session.get(Record, "preferences").revision,
        "sources": [dump(r) for r in source_rows],
        "source_errors": errors,
        "web_sources": [{k: p.get(k) for k in ("title", "url", "date", "kind")} for p in web_pages],
        "tool_results": tool_results,
        "programs": list(unique_items.values()),
    }
    explicit = bool(
        re.search(r"设置|修改|改成|改为|更新|保存|帮我把|请把|请将", data.get("text", ""))
        and re.search(r"意向|预算|国家|地区|方向|专业|学制|目标", data.get("text", ""))
        and not re.search(r"如果|假设|也许|举例|不要|暂不|不修改", data.get("text", ""))
    )
    if proposal and explicit:
        pref = get(session, "preferences", "preferences")
        expected = context["preferences"]["revision"]
        session.refresh(pref)
        if pref.revision == expected:
            prior = copy.deepcopy(pref.data)
            change(session, pref, proposal, expected, reason="explicit_chat_instruction")
            mark_stale(
                session,
                "已按明确指令更新申请意向，请复核旧建议。",
                changed_kind="preferences",
                changed_id=pref.id,
            )
            message.update(
                applied_preferences={"previous": prior, "revision": pref.revision},
                proposal=None,
            )
    # Refresh before saving memory so a draft edited while the model ran is preserved.
    session.refresh(conv)
    row = create(session, "message", {"conversation_id": conv.id, "role": "assistant", **message})
    change(
        session,
        conv,
        {
            **conv.data,
            "summary": str(
                output.get("memory_summary") or conv.data.get("summary") or message["content"][:800]
            )[:6000],
            "context_memory": memory,
            "last_message_id": row.id,
        },
        reason="conversation_continued",
    )
    return {"message_id": row.id}, merge_usage(memory_usage, usage), stop


async def discovery_operation(session, data):
    from .program_catalog import attach_program, canonical, matches, key as catalog_key, fresh

    catalog = session.info.get("catalog")
    preferences = get(session, "preferences", "preferences").data
    preference_revision = get(session, "preferences", "preferences").revision
    n = max(1, min(int(data.get("n", 8)), 30))
    hybrid = data.get("strategy") == "hybrid"
    if hybrid and data.get("include_references") and catalog:
        from .workflow_discovery import library_rows

        rows, more = library_rows(
            session,
            catalog,
            preferences,
            data.get("query", "")[:300],
            2000,
            data.get("university", "")[:250],
        )
        usage = {}
        online = "library"
        stop = "library_selected"
        if len(rows) < n:
            # Online discovery supplements this population; it must never replace it.
            extra, usage, stop = await discovery_operation(
                session, {**data, "include_references": False}
            )
            online = extra.get("online_status", "searched")
            seen_urls = {canonical(r["data"]["official_url"]) for r in rows}
            seen_names = {
                (r["data"]["university"].casefold(), r["data"]["title"].casefold()) for r in rows
            }
            from .workflow_discovery import known_hard_mismatch

            for item in extra.get("programs", []):
                row = get(session, item["program_id"], "program")
                url = canonical(row.data["official_url"])
                name = (row.data["university"].casefold(), row.data["title"].casefold())
                if (
                    url in seen_urls
                    or name in seen_names
                    or not matches(row.data, preferences, data.get("query", ""))
                    or known_hard_mismatch(row.data, preferences)
                ):
                    continue
                if (
                    data.get("university")
                    and data["university"].casefold() not in row.data["university"].casefold()
                ):
                    continue
                seen_urls.add(url)
                seen_names.add(name)
                rows.append(dump(row))
        chosen = rows[:n]
        return (
            {
                "programs": [{"program_id": r["id"], "reason": ""} for r in chosen],
                "library_rows": chosen,
                "actual_count": len(chosen),
                "matched_count": len(rows),
                "more_matches": more,
                "shortage": max(0, n - len(chosen)),
                "cache_hit": online == "library",
                "online_status": online,
                "note": "",
                "preference_revision": preference_revision,
            },
            usage,
            stop,
        )
    if data.get('_run_id') and (running := session.get(WorkflowRun, data['_run_id'])):
        event(session, running, '正在查询项目库，优先复用有效的官网记录。')
    local = catalog.list(preferences, data.get("query", "")) if catalog and hybrid else []
    if data.get("university"):
        local = [r for r in local if data["university"].casefold() in r["university"].casefold()]
    cache_key = (
        catalog.search_key(preferences, n, data.get("university", ""), data.get("query", ""))
        if catalog and hybrid
        else None
    )
    cached = catalog.cached_search(cache_key) if cache_key and not data.get("refresh") else None
    selected = []
    if cached is not None:
        selected = [
            r
            for pid in cached
            if (r := catalog.data(pid))
            and fresh(r['expires_at'])
            and r['verification'] != 'needs_review'
            and matches(r, preferences, data.get('query', ''))
        ]
    if cached is not None and len(selected) != len(cached):
        cached = None
        selected = []
    if (
        cached is None
        and len(
            [r for r in local if fresh(r['expires_at']) and r['verification'] != 'needs_review']
        )
        >= n
        and not data.get("refresh")
    ):
        selected = [
            r for r in local if fresh(r['expires_at']) and r['verification'] != 'needs_review'
        ][:n]
    if cached is not None or selected:
        found = [
            {
                "program_id": attach_program(session, r).id,
                "reason": "项目库中符合当前地区与专业方向的项目；录取资格仍需核对。",
            }
            for r in selected[:n]
        ]
        session.commit()
        return (
            {
                "programs": found,
                "actual_count": len(found),
                "cache_hit": True,
                "online_status": "cached",
                "note": f"已从项目库复用 {len(found)} 个项目，本次没有重复联网搜索。",
                "issues": [],
                "preference_revision": preference_revision,
            },
            {},
            'catalog_reused',
        )
    found = []
    usage = {}
    stop = 'catalog_only'
    issue = ''
    if hybrid:
        for entry in local[:n]:
            found.append(
                {
                    "program_id": attach_program(session, entry).id,
                    "reason": "符合已选择的地区与专业方向；申请要求需按申请季核对。",
                }
            )
        session.commit()
    try:
        if hybrid:
            from .identity import current_identity

            who = current_identity.get()
            attempts = sum(
                1
                for r in session.scalars(select(WorkflowRun))
                if r.kind == 'discover' and r.created_at[:10] == now_iso()[:10] and bool(r.usage)
            )
            if who and not who.get('user_id') and attempts >= 5:
                raise ValueError("今日访客联网补充次数已用完，仍可使用项目库和已缓存结果。")
        live, usage, stop = await live_discovery_operation(
            session,
            {
                **data,
                "n": max(1, n - len(found)) if hybrid else n,
                "exclude_urls": [
                    get(session, x["program_id"], "program").data["official_url"] for x in found
                ],
            },
        )
        known = {get(session, x["program_id"], "program").data["official_url"] for x in found}
        found += [
            x
            for x in live["programs"]
            if get(session, x["program_id"], "program").data["official_url"] not in known
            and (not hybrid or matches(get(session, x["program_id"], "program").data, preferences))
        ]
        issues = live.get("issues", [])
        note = f"已从官网核对 {len(live['programs'])} 个项目的身份。申请要求、费用和截止日期需在详情中另行研究。"
    except ValueError as error:
        if not hybrid:
            raise
        issue = str(error).replace(os.getenv("DEEPSEEK_API_KEY", "") or "__no_key__", "[REDACTED]")[
            :350
        ]
        issues = []
        note = '联网补充暂不可用，下面仍可查看项目库结果。' + (
            '服务尚未配置。' if '尚未配置' in issue else ('请稍后重试。')
        )
    if catalog:
        public_ids = []
        for item in found:
            row = get(session, item['program_id'], 'program')
            # Share only identities supported by an official page; never user notes or match reasons.
            if row.data.get('domain_status') == 'known_official':
                existing = catalog.data(catalog_key(canonical(row.data['official_url'])))
                if existing:
                    public_ids.append(existing['id'])
        if cache_key and not issue and len(public_ids) == len(found):
            catalog.remember_search(cache_key, public_ids)
    return (
        {
            "programs": found[:n],
            "actual_count": len(found[:n]),
            "cache_hit": False,
            "online_status": "unavailable" if issue else "searched",
            "note": f"找到 {len(found[:n])} 个项目。" + note,
            "issues": issues,
            "shortage": max(0, n - len(found)),
            "preference_revision": preference_revision,
        },
        usage,
        stop,
    )


async def live_discovery_operation(session, data):
    from .program_catalog import country_code

    if data.get('_run_id') and (running := session.get(WorkflowRun, data['_run_id'])):
        event(session, running, '正在联网查找学校官方项目页面。')
    pref = session.get(Record, "preferences")
    context = confirmed_context(session, "advisor", {"type": "workspace"})
    context.update(
        task="Discover real master's programs using web search. Support all chosen countries and directions. Return programs entries: university,title,degree,country,city,official_url,quote (exact short supporting text),reason. Only official institutional program pages. Do not fabricate a number of results; report shortages. Do not assert eligibility. Do not use rankings without sourced edition.",
        requested_number=min(int(data.get("n", 8)), 30),
        university=data.get("university", ""),
        query=data.get("query", ""),
        exclude_urls=data.get("exclude_urls", []),
        catalog=(
            session.info["catalog"].university_index(pref.data)
            if session.info.get("catalog")
            else UNIVERSITIES
        ),
    )
    output, usage, stop = await model_json(context, DiscoveryOutput, search=True, max_tokens=8000)
    if data.get('_run_id') and (running := session.get(WorkflowRun, data['_run_id'])):
        event(session, running, '正在逐个核对官网，只有可定位的真实项目会加入结果。')
    found = []
    issues = []
    seen = set()
    for candidate in output["programs"]:
        url = str(candidate.get("official_url", "")).split("#")[0].rstrip("/")
        if not url or url in seen or url in data.get("exclude_urls", []):
            continue
        seen.add(url)
        if len(found) >= min(int(data.get("n", 8)), 30):
            break
        pages, errors = await read_sources(session, [url], maximum=1)
        if not pages:
            issues += errors
            continue
        source = pages[0]
        title = str(candidate.get("title", ""))[:300]
        quote = str(candidate.get("quote", ""))
        if (
            not title
            or not quote
            or normalized(title) not in normalized(source.data["text"])
            or normalized(quote) not in normalized(source.data["text"])
        ):
            issues.append(
                {"url": url, "error": "项目身份缺少可定位的网页证据，未作为已发现项目保存。"}
            )
            continue
        domain = institution_domain(url)
        known = next((u for u in UNIVERSITIES if domain == u["domain"]), None)
        if not known and session.info.get('catalog'):
            known = session.info['catalog'].institution(domain)
        university = str(candidate.get('university', known['name'] if known else ''))[:250]
        identity_name = re.sub(
            r'\b(university|college|institute|of|technology|the)\b', '', university, flags=re.I
        )
        identity_name = re.sub(r'[^a-z0-9]', '', identity_name.casefold())
        if (
            not known
            and normalized(university) not in normalized(source.data['text'])
            and (
                not identity_name
                or identity_name not in re.sub(r'[^a-z0-9]', '', domain.casefold())
            )
        ):
            issues.append({'url': url, 'error': '学校身份未能从官方页面核实，未加入项目库。'})
            continue
        prior = next(
            (r for r in records(session, "program") if r.data["official_url"].rstrip("/") == url),
            None,
        )
        if prior:
            program = prior
        else:
            program = create(
                session,
                "program",
                {
                    "university": known["name"] if known else university,
                    "title": title,
                    "degree": str(candidate.get("degree", "硕士"))[:80],
                    "country": country_code(
                        candidate.get("country", known["country"] if known else "")
                    ),
                    "city": candidate.get("city", known.get("city", "") if known else ""),
                    "official_url": url,
                    "official_domain": domain,
                    "domain_status": "known_official"
                    if known
                    or domain.endswith(
                        (
                            ".edu",
                            ".ac.uk",
                            ".edu.hk",
                            ".edu.mo",
                            ".ac.jp",
                            ".ac.kr",
                            ".edu.sg",
                            ".edu.au",
                            ".edu.cn",
                            ".ac.nz",
                        )
                    )
                    else "needs_review",
                    "fields": {
                        "overview": {
                            "value": quote,
                            "status": "needs_review",
                            "source_ids": [source.id],
                            "quote": quote,
                            "cycle": "",
                            "note": "发现阶段，需继续研究要求。",
                        }
                    },
                    "requirements": [],
                    "manual_checks": {},
                    "source_ids": [source.id],
                    "legacy_id": None,
                    "note": "学校官网身份待人工确认。" if not known else "",
                    "research_revision": 0,
                    "researched_at": None,
                },
            )
        catalog = session.info.get("catalog")
        if catalog and program.data.get("domain_status") == "known_official":
            catalog.put({**program.data, "topics": program.data["title"]})
        found.append(
            {
                "program_id": program.id,
                "reason": str(candidate.get("reason", ""))[:3000],
                "source_id": source.id,
                "preference_revision": pref.revision,
            }
        )
        session.commit()
    return (
        {"programs": found, "note": output["note"], "issues": issues, "actual_count": len(found)},
        usage,
        stop,
    )


async def research_operation(session, data):
    if os.getenv('ICOMPASS_RESEARCH_ENGINE', 'harness') == 'legacy':
        return await legacy_research_operation(session, data)
    return await run_research(session, data, model_json, fetch_page)


async def legacy_research_operation(session, data):
    program = get(session, data["program_id"], "program")
    base_revision = program.revision
    from .program_catalog import cycle_key, apply_snapshot, public_snapshot

    catalog = session.info.get("catalog")
    cycle = cycle_key(get(session, "preferences", "preferences").data)
    cached = (
        catalog.snapshot(program.data["official_url"], cycle)
        if catalog and not data.get("refresh")
        else None
    )
    if (
        cached
        and data.get('purpose') == 'materials'
        and cached.get('program', {}).get('catalog_info', {}).get('materials_schema_version') != 2
    ):
        cached = None
    if cached:
        return apply_snapshot(session, program, cached), {}, 'official_snapshot_reused'
    domain = institution_domain(program.data["official_url"])
    pages, errors = await read_sources(
        session, [program.data["official_url"]], domain=domain, maximum=1
    )
    if not pages:
        supplied = [
            get(session, sid, "source")
            for sid in program.data.get("source_ids", [])
            if get(session, sid, "source").data.get("origin") == "user_provided"
        ]
        if not supplied:
            raise ValueError("项目官网无法读取，未生成要求。可重试或在详情中粘贴官方文字再研究。")
        pages = supplied[-5:]
        errors.append(
            {
                "url": program.data["official_url"],
                "error": "使用用户提供的官网文字；本次未能自动读取原页面，须人工复核。",
            }
        )
    page_limit = max(1, min(12, int(os.getenv("RESEARCH_PAGE_LIMIT", "9"))))
    visited = {p.data['url'].split('#')[0].rstrip('/') for p in pages}
    queue = list(pages[0].data.get('links', []))
    while queue and len(pages) < page_limit:
        batch = []
        while queue and len(batch) < min(1 if len(pages) == 1 else 3, page_limit - len(pages)):
            url = queue.pop(0).split('#')[0].rstrip('/')
            if url in visited:
                continue
            visited.add(url)
            batch.append(url)
        if not batch:
            break

        # Only fetch concurrently; persist source records sequentially in this Session.
        async def read_one(url):
            try:
                return await fetch_page(url, allowed_domain=domain)
            except Exception as error:
                return {'error': str(error)[:200], 'url': url}

        discovered = []
        for page in await asyncio.gather(*(read_one(url) for url in batch)):
            if page.get('error'):
                errors.append(page)
                continue
            source = create(
                session,
                'source',
                {
                    **page,
                    'observed_at': now_iso(),
                    'origin': 'web',
                    'retrieved': True,
                    'domain': institution_domain(page['url']),
                },
            )
            pages.append(source)
            discovered.extend(
                link for link in page.get('links', []) if link.rstrip('/') not in visited
            )
        queue = list(dict.fromkeys([*discovered, *queue]))
        session.commit()
    if data.get('_run_id') and (running := session.get(WorkflowRun, data['_run_id'])):
        event(session, running, f'已读取 {len(pages)} 个官方页面，正在提取课程、要求、材料与费用。')
    context = {
        "task": "Extract exact master's program facts ONLY from supplied actual webpage text. All user-facing titles, explanations and summaries must be in Chinese; exact original essay questions and supporting quotes stay in the original language. Each fields value must be {value,status,source_url,quote,cycle,note}. Use needs_review, not reviewed. Field keys are listed. Requirements use id,title,category,text,necessity(required/recommended/optional/not_accepted/conditional/unknown),operator(AND/OR),criteria(field,minimum,maximum,scale,components,accepted,valid_months,version),applicable_cycle,applies_to,source_url,quote. Keep each document type independent: SOP/letter of intent, personal statement, CV/resume, recommendation letters, transcripts. Put their actual prompt, page/word limit, format and required count into document_requirements. Combine score validity, accepted versions and exemptions into the corresponding language or GRE/GMAT entry; these are rules, not separate materials. Mark exams not required by the programme as not_accepted. Never mix MSCS with Fifth Year MS or PhD admissions. Accepted language alternatives are OR. Only explicit numeric values. Match the exact requested programme, campus and degree. Table cells separated by | belong to different campus columns: use only the requested campus column, never combine its test scores with another column. Do not use a different Cornell Tech/Ithaca or online/on-campus programme's policy merely because it shares a university domain. University-wide policies must state their scope. Include curriculum meaning, credits system, representative courses, capstone/thesis and real semester/month duration, conditions, exam versions and subscores, credential evaluation applicability, letter types and document original questions/limits. Document_requirements: title,type,prompt,limit,unit,format,language,necessity,stage,deadline,source_url,quote. Unknown prompt stays empty. Intakes: year,term,month,label,source_url,quote. Preserve actual date precision/timezones/rounds; deadlines structured {date,timezone,applicable_cycle_confirmed} ONLY if all explicitly present for requested intake, otherwise preserve readable raw text. Costs structured amount,currency,basis,academic_year,applicant_group; never currency-convert. Do not infer next cycle or general rules apply universally.",
        "program": dump(program),
        "groups": GROUPS,
        "intakes": [
            dump(i) for i in records(session, "intake") if i.data["program_id"] == program.id
        ],
        "requested_intake": get(session, "preferences", "preferences").data.get("windows", []),
        "pages": [
            {"url": p.data["url"], "title": p.data["title"], "text": p.data["text"][:24000]}
            for p in pages
        ],
    }
    output, usage, stop = await model_json(context, ResearchOutput, max_tokens=12000)

    def supported(item):
        url = str(item.get("source_url", ""))
        quote = str(item.get("quote", ""))
        source = next((s for s in pages if s.data["url"].rstrip("/") == url.rstrip("/")), None)
        return (
            source
            if source
            and len(quote.strip()) >= 8
            and normalized(quote) in normalized(source.data["text"])
            else None
        )

    cells = {}
    for key, raw in output["fields"].items():
        if key not in {f for g in GROUPS.values() for f in g["fields"]} or key == "official_url":
            continue
        if not isinstance(raw, dict):
            continue
        source = supported(raw)
        if not source:
            continue
        cells[key] = Cell(
            value=raw.get("value"),
            status="needs_review",
            source_ids=[source.id],
            quote=str(raw.get("quote", ""))[:3000],
            cycle=str(raw.get("cycle", ""))[:100],
            note=str(raw.get("note", ""))[:3000],
        ).model_dump(mode="json")

    def numeric_evidence(text):
        values = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))}
        words = {
            "one": 1,
            "two": 2,
            "three": 3,
            "four": 4,
            "five": 5,
            "six": 6,
            "seven": 7,
            "eight": 8,
            "nine": 9,
            "ten": 10,
            "twelve": 12,
            "twenty": 20,
            "thirty": 30,
        }
        values.update(n for word, n in words.items() if re.search(r"\b" + word + r"\b", text, re.I))
        return values

    reqs = []
    for raw in output["requirements"]:
        if not isinstance(raw, dict):
            continue
        source = supported(raw)
        if not source:
            continue
        numbers = numeric_evidence(str(raw.get("quote", "")))
        # A valid source URL/quote alone does not substantiate invented thresholds
        # in the readable summary. Preserve the actual source wording in that case.
        if not numeric_evidence(str(raw.get("text", ""))) <= numbers:
            raw["text"] = str(raw.get("quote", ""))

        def supported_number(value):
            try:
                return float(value) in numbers
            except (TypeError, ValueError, OverflowError):
                return False

        safe = []
        for criterion in raw.get("criteria") or []:
            if not isinstance(criterion, dict):
                continue
            components = criterion.get("components") or {}
            if not isinstance(components, dict):
                continue
            thresholds = [criterion.get("minimum"), criterion.get("maximum"), *components.values()]
            if any(v is not None and not supported_number(v) for v in thresholds):
                continue
            criterion = copy.deepcopy(criterion)
            if criterion.get("scale") is not None and not supported_number(criterion["scale"]):
                criterion["scale"] = None
            safe.append(criterion)
        raw["criteria"] = safe
        raw = {k: v for k, v in raw.items() if k in Requirement.model_fields}
        raw.update(
            id=str(raw.get("id") or fingerprint(raw)[:20]), source_ids=[source.id], reviewed=False
        )
        try:
            reqs.append(Requirement.model_validate(raw).model_dump(mode="json"))
        except Exception:
            continue
    if data.get("purpose") == "materials":
        from .workflow_materials import build_items

        valid_docs = []
        for i, raw in enumerate(output["document_requirements"]):
            if not isinstance(raw, dict) or not supported(raw):
                continue
            try:
                candidate = DocumentRequirementData.model_validate(
                    {k: v for k, v in raw.items() if k in DocumentRequirementData.model_fields}
                ).model_dump(mode="json")
                valid_docs.append({"id": str(i), "data": candidate})
            except (TypeError, ValueError):
                continue
        _, covered = build_items({}, valid_docs)
        if not {"cv", "recommendations", "transcripts"} <= covered or not {"sop", "ps"} & covered:
            # A broad facts extraction can omit short document bullets. Give those actual
            # source passages a bounded, document-only pass, using the same quote checks.
            passages = []
            pattern = r"resume|curriculum vitae|(?<![A-Za-z])CV(?![A-Za-z])|statement of purpose|personal statement|letter of intent|recommendation|transcript"
            for source in pages:
                text = source.data["text"]
                chunks = []
                for match in list(re.finditer(pattern, text, re.I))[:8]:
                    chunk = text[max(0, match.start() - 500) : min(len(text), match.end() + 900)]
                    if chunk not in chunks:
                        chunks.append(chunk)
                if chunks:
                    passages.append(
                        {"url": source.data["url"], "text": "\n---\n".join(chunks)[:12000]}
                    )
            if passages:
                try:
                    focused, extra_usage, _ = await model_json(
                        {
                            "task": "Extract ONLY explicit application document requirements from these actual school webpage passages for the exact programme and campus. Return fields={}, requirements=[], intakes=[], summary='' and document_requirements entries. Use type=SOP for letter of intent, type=CV for resume. Every explicit mandatory document has necessity=required; use conditional for documents needed only in stated circumstances. Do not discuss other campuses in the prompt text. For example, when the requested city is Vancouver, omit Okanagan policies completely. Separate CV/resume, SOP/letter of intent, personal statement, transcripts, degree certificates and recommendation letters. Use type=transcripts for transcripts, type=degree_certificate for certificates, type=academic_letter for reference letters. Describe actual upload requirements; prerequisite course eligibility is not a transcript upload instruction. Preserve actual questions, word/page limits and PDF format. Each entry MUST include source_url copied exactly and a quote copied VERBATIM as a contiguous substring of the page, including spelling; do not paraphrase the quote. Chinese title/prompt may summarize faithfully; language='' if unspecified. Do not borrow rules from a different programme, campus or fifth-year masters. Do not invent any requirement not explicitly present.",
                            "program": {
                                "university": program.data["university"],
                                "title": program.data["title"],
                                "city": program.data.get("city", ""),
                            },
                            "pages": passages,
                        },
                        ResearchOutput,
                        max_tokens=5000,
                    )
                    output["document_requirements"].extend(focused["document_requirements"])
                    usage = {
                        key: usage.get(key, 0) + extra_usage.get(key, 0)
                        for key in set(usage) | set(extra_usage)
                        if isinstance(usage.get(key, 0), (int, float))
                        and isinstance(extra_usage.get(key, 0), (int, float))
                    }
                except ValueError:
                    pass
    session.refresh(program)
    current = get(session, program.id, "program")
    if current.revision != base_revision:
        raise ValueError("研究期间项目已被修改，结果未覆盖新版本；请重新研究。")
    updated = {
        **program.data,
        "fields": {**program.data.get("fields", {}), **cells},
        "requirements": reqs,
        "source_ids": list(
            dict.fromkeys(program.data.get("source_ids", []) + [p.id for p in pages])
        ),
        "research_revision": program.data.get("research_revision", 0) + 1,
        "researched_at": now_iso(),
        "note": output["summary"],
    }
    for key in ("title", "university", "degree", "country", "city", "department"):
        if (
            key in cells
            and isinstance(cells[key]["value"], str)
            and (not updated.get(key) or str(updated.get(key, "")).startswith("待核对"))
        ):
            updated[key] = cells[key]["value"][:300]
    updated["catalog_info"] = {
        **updated.get("catalog_info", {}),
        "materials_checked_at": now_iso(),
        "materials_schema_version": 2,
    }
    change(session, program, updated, base_revision, reason="official_research")
    intake_ids = []
    for raw in output["intakes"]:
        source = supported(raw)
        if not source:
            continue
        row = create(
            session,
            "intake",
            {
                "program_id": program.id,
                "year": raw.get("year"),
                "term": str(raw.get("term", "unknown")),
                "month": raw.get("month"),
                "label": str(raw.get("label", "待核对申请季"))[:120],
                "source_ids": [source.id],
            },
        )
        intake_ids.append(row.id)
    doc_ids = []
    for raw in output["document_requirements"]:
        source = supported(raw)
        if not source:
            continue
        clean = {k: v for k, v in raw.items() if k in DocumentRequirementData.model_fields}
        if clean.get("limit") is not None:
            try:
                limit = float(clean["limit"])
                clean["limit"] = (
                    int(limit)
                    if limit >= 1
                    and limit.is_integer()
                    and limit in numeric_evidence(str(raw.get("quote", "")))
                    else None
                )
            except (TypeError, ValueError, OverflowError):
                clean["limit"] = None
        clean.update(program_id=program.id, source_ids=[source.id], confirmed=False)
        try:
            clean = DocumentRequirementData.model_validate(clean).model_dump(mode="json")
        except Exception:
            continue
        old = next(
            (
                r
                for r in records(session, "document_requirement")
                if r.data.get("program_id") == program.id
                and r.data.get("type") == clean["type"]
                and r.data.get("prompt") == clean["prompt"]
            ),
            None,
        )
        if old:
            change(session, old, {**old.data, **clean}, reason="official_requirement_refreshed")
            doc_ids.append(old.id)
        else:
            doc_ids.append(create(session, "document_requirement", clean).id)
    if catalog and data.get("purpose") != "materials":
        snapshot = public_snapshot(
            session,
            program,
            field_keys=list(cells),
            intake_ids=intake_ids,
            document_ids=doc_ids,
            source_ids=[p.id for p in pages],
        )
        if snapshot and cells:
            catalog.remember_snapshot(program.data["official_url"], cycle, snapshot)
    mark_stale(session, "项目官网研究已更新，请复核相关分析、计划和文书。")
    return (
        {
            "note": f"已读取 {len(pages)} 个官方页面，提取 {len(cells)} 个有原文依据的字段。未找到的内容仍保留为待确认。",
            "program_id": program.id,
            "field_count": len(cells),
            "requirement_count": len(reqs),
            "source_ids": [p.id for p in pages],
            "issues": errors,
            "intake_ids": intake_ids,
            "document_requirement_ids": doc_ids,
        },
        usage,
        stop,
    )


async def recommendation_operation(session, data):
    n = int(data.get("n", 8))
    if not 1 <= n <= 100:
        raise ValueError("推荐数量需为 1–100。")
    pool = [r for r in records(session, "candidate") if r.data["status"] != "excluded"]
    if not pool and not data.get("allow_search"):
        return (
            {"items": [], "requested": n, "shortage": "候选池为空，请先发现或添加项目。"},
            {},
            "needs_input",
        )
    extra_ids = []
    discovery_usage = {}
    if data.get("allow_search") and len(pool) < n:
        discovered, discovery_usage, _ = await discovery_operation(
            session, {"n": min(30, n - len(pool))}
        )
        extra_ids = [x["program_id"] for x in discovered["programs"]]
    from .workflow_matching import preference_checks

    preferences = get(session, "preferences", "preferences").data
    programs = list(
        {
            r.id: r
            for r in [
                *[get(session, c.data["program_id"], "program") for c in pool],
                *[get(session, pid, "program") for pid in extra_ids],
            ]
        }.values()
    )
    context = confirmed_context(session, "advisor", {"type": "shortlist"})
    context.update(
        task="Rank ONLY the supplied candidate programs according to stated goals and hard constraints, no admission odds. Return items: program_id,reason,pros,cons,unknowns,source_ids. Do not pad the requested count or invent sources. Explicitly flag hard mismatches as alternatives requiring relaxation; unknown is not fail. User makes final application decisions.",
        requested=n,
        scope="existing_shortlist",
        programs=[
            {**dump(p), "constraint_checks": preference_checks(p, preferences)} for p in programs
        ],
        instructions=data.get("instructions", ""),
    )
    output, usage, stop = await model_json(context, RecommendationOutput, max_tokens=9000)
    usage = {
        key: usage.get(key, 0) + discovery_usage.get(key, 0)
        for key in set(usage) | set(discovery_usage)
        if isinstance(usage.get(key, 0), (int, float))
        and isinstance(discovery_usage.get(key, 0), (int, float))
    }
    allowed = {p.id for p in programs}
    seen = set()
    items = []
    for item in output["items"]:
        pid = item.get("program_id")
        if pid not in allowed or pid in seen:
            continue
        seen.add(pid)
        item.update(preference_checks(get(session, pid, "program"), preferences))
        item["source_ids"] = [
            s
            for s in item.get("source_ids", [])
            if (session.get(Record, s) and session.get(Record, s).kind == "source")
        ]
        items.append(item)
        if len(items) >= n:
            break
    result = {
        "items": items,
        "requested": n,
        "actual": len(items),
        "shortage": output["shortage"]
        or ("可靠候选数量少于请求，未凑数。" if len(items) < n else ""),
        "basis": output["basis"],
        "scope": "shortlist_and_new_discovery" if extra_ids else "existing_shortlist",
        "preference_revision": session.get(Record, "preferences").revision,
        "stale": False,
    }
    row = create(session, "recommendation", result)
    return {**result, "recommendation_id": row.id}, usage, stop


def writing_context(session, document_id):
    ctx = confirmed_context(session, 'teacher', {'type': 'document', 'id': document_id})
    ctx.pop('today', None)  # A date rollover alone does not revoke an existing proposal.
    document = get(session, document_id, 'document')
    if document.data.get('requirement_id'):
        ctx['actual_document_requirement'] = dump(
            get(session, document.data['requirement_id'], 'document_requirement')
        )
    if document.data.get('recommender_id'):
        ctx['recommender_relationship'] = dump(
            get(session, document.data['recommender_id'], 'recommender')
        )
    return ctx


async def writing_operation(session, data):
    from .agents.specialist import run_specialist

    chat = data.get('action') == 'chat'
    history = (
        [
            dump(row)
            for row in records(session, 'message')
            if row.data.get('conversation_id') == data.get('conversation_id')
        ]
        if chat
        else []
    )

    def scoped_context():
        return {
            'context': writing_context(session, data['document_id'])
            if data.get('document_id')
            else confirmed_context(session, 'teacher', {'type': 'workspace'}),
            'request': {k: v for k, v in data.items() if k != '_run_id'},
        }

    async def work(runtime, initial, skill):
        async def bounded_model(context, schema, **kwargs):
            context = {**context, 'business_skill': skill['instructions']}
            return (
                await runtime.call_model(
                    context, schema, max_tokens=kwargs.get('max_tokens', 11000)
                ),
                runtime.usage,
                'stop',
            )

        if chat:
            result, usage, stop = await writing_chat_turn(
                session, data, history, model=bounded_model
            )
        else:
            result, usage, stop = await legacy_writing_operation(session, data, model=bounded_model)
        return result, stop

    return await run_specialist(
        session,
        data,
        agent='writing',
        skill_name='write-document',
        tool_name='prepare_draft',
        context=scoped_context,
        work=work,
        model=model_json,
        trace=context_trace(session, data),
        context_tokens=96000,
    )


async def legacy_writing_operation(session, data, model=None):
    document = get(session, data["document_id"], "document")
    base_revision = document.revision
    source_context_signature = fingerprint(writing_context(session, document.id))
    context = confirmed_context(session, "teacher", {"type": "document", "id": document.id})
    if document.data.get("requirement_id"):
        context["actual_document_requirement"] = dump(
            get(session, document.data["requirement_id"], "document_requirement")
        )
    action = data.get("action", "draft")
    if action not in {"outline", "draft", "revise", "selection", "feedback"}:
        raise ValueError("不支持的写作操作。")
    if document.data["type"] in {"academic_letter", "professional_letter"}:
        if not document.data.get("recommender_id"):
            raise ValueError("先选择真实推荐人并补充直接观察的事例。")
        recommender = get(session, document.data["recommender_id"], "recommender")
        if not recommender.data.get("observations").strip():
            return (
                {
                    "needs_input": "推荐人直接观察的具体事例尚未提供，请先补充；不会把简历背景自动写成推荐人的亲身观察。"
                },
                {},
                "needs_input",
            )
        context["recommender_relationship"] = dump(recommender)
    context.update(
        task="Produce a proposed writing change only, never overwrite the document. Draft immediately using supplied facts and stories. Missing facts use [待补充]; do not block drafting to interview. Reference/sample writing is allowed and must be labeled as an example. Why program paragraphs use only actual sourced program resources; mark specific customization in customization. No wrong-school names/resources. Internal references remain in metadata, not final prose. User can edit before acceptance.",
        action=action,
        instructions=str(data.get("instructions", "")),
        selection=str(data.get("selection", "")),
    )
    output, usage, stop = await generate_writing_output(session, context, data, model)
    if document.revision != base_revision:
        raise ValueError('正文已更新，请重新生成建议。')
    version = store_writing_version(
        session, document, context, data, output, base_revision, source_context_signature, action
    )
    return (
        {"version_id": version.id, "document_id": document.id, "questions": output["questions"]},
        usage,
        stop,
    )


async def generate_writing_output(session, context, data, model=None):
    context, stats = fit_context(context, WritingOutput, output_tokens=11000)
    context_trace(session, data)('context_prepared', {'phase': 'writing', **stats})
    output, usage, stop = await (model or model_json)(context, WritingOutput, max_tokens=11000)
    return output, usage, stop


def store_writing_version(
    session, document, context, data, output, base_revision, source_context_signature, action
):
    allowed = {m['id'] for m in context['permitted_materials']}
    req = context.get('actual_document_requirement', {}).get('data', {})
    version = create(
        session,
        "document_version",
        {
            "document_id": document.id,
            "base_revision": base_revision,
            "action": action,
            "content": output["content"],
            "feedback": output["feedback"],
            "questions": output["questions"],
            "material_ids": [x for x in output["used_material_ids"] if x in allowed],
            "experience_ids": [r["id"] for r in context["confirmed_experiences"]],
            "customization": output["customization"],
            "selection": data.get("selection", ""),
            "selection_start": data.get("selection_start"),
            "selection_end": data.get("selection_end"),
            "accepted": False,
            "source_program_revision": context["programs"][0]["revision"]
            if context["programs"]
            else None,
        },
    )
    metrics = count_text(output['content'])
    limit = req.get('limit')
    unit = req.get('unit', 'unknown')
    version.data = {
        **version.data,
        'source_context_signature': source_context_signature,
        'quality_report': {
            'checks': {
                'material_references_in_scope': True,
                'actual_prompt_supplied': bool(req.get('prompt')),
                'body_requires_acceptance': True,
            },
            'metrics': {
                **metrics,
                'limit': limit,
                'unit': unit,
                'over_limit': bool(limit and unit in metrics and metrics[unit] > limit),
            },
            'requires_review': [
                '事实是否准确、是否回答题目',
                '学校匹配与表达质量',
                '页数、排版及原文未明确的要求',
            ],
        },
    }
    # Keep the initial revision consistent with the actual saved artifact.
    revision = session.scalar(
        select(WorkflowRevision).where(WorkflowRevision.record_id == version.id)
    )
    revision.data = version.data
    return version


async def writing_chat_turn(session, data, history, model):
    conv = get(session, data['conversation_id'], 'conversation')
    if conv.data.get('role') != 'teacher':
        raise ValueError('请选择文书写作对话。')
    document = get(session, data['document_id'], 'document') if data.get('document_id') else None
    context = (
        writing_context(session, document.id)
        if document
        else confirmed_context(session, 'teacher', {'type': 'workspace'})
    )
    if not document:
        context['programs'] = []
    base_revision = document.revision if document else None
    signature = fingerprint(writing_context(session, document.id)) if document else None
    context.update(
        agent='writing',
        task='You are the Writing Agent. Respond to the CURRENT user request. If asked to draft or revise, return the actual complete prose in content, not only a plan or feedback. Generating prose is permitted: never claim you lack permission to write. Feedback must not replace content. Use all supplied workspace stories, prioritize document-selected stories, and use personal facts supplied by the user in this conversation; quoted examples and hypothetical facts are not personal evidence. Draft first. Do not require material permissions or repeated factual confirmation. For requests for reference examples, produce an explicitly labeled fictional example. For a personal draft, use [待补充] for missing facts and list any remaining questions after the prose. With no supplied school prompt, a general draft is allowed: do not invent a school-specific requirement. Use [待补充] for genuinely missing details. Proposed prose is saved as a version and requires user acceptance before replacing the editor body.',
        current_request=data.get('text', ''),
    )
    context, memory, _ = await prepare_conversation(
        context,
        history,
        conv.data.get('context_memory'),
        role='teacher',
        model=model,
        trace=context_trace(session, data),
    )
    output, usage, stop = await generate_writing_output(session, context, data, model)
    content = '\n\n'.join(
        part.strip() for part in [output['content'], output['feedback']] if part.strip()
    )
    if not content and not output['questions']:
        raise ValueError('Writing Agent 没有返回正文或回复，请重试。')
    version = None
    if document and output['content'].strip():
        if document.revision != base_revision:
            raise ValueError('正文已更新，请使用最新版本重新生成。')
        version = store_writing_version(
            session,
            document,
            context,
            data,
            output,
            base_revision,
            signature,
            'revise' if document.data.get('content') else 'draft',
        )
    message = create(
        session,
        'message',
        {
            'conversation_id': conv.id,
            'role': 'assistant',
            'content': content,
            'questions': output['questions'],
            'material_proposals': output['material_proposals'],
            'version_id': version.id if version else None,
            'document_id': document.id if document else None,
        },
    )
    session.refresh(conv)
    change(
        session,
        conv,
        {
            **conv.data,
            'last_message_id': message.id,
            'context_memory': memory,
            'summary': str(
                output.get('memory_summary') or conv.data.get('summary') or content[:800]
            )[:6000],
        },
        reason='writing_conversation_continued',
    )
    return (
        {
            'message_id': message.id,
            'version_id': version.id if version else None,
            'document_id': document.id if document else None,
        },
        usage,
        stop,
    )


async def contact_operation(session, data):
    person = get(session, data["recommender_id"], "recommender")
    if not person.data.get("relationship", "").strip():
        return (
            {"needs_input": "请先补充真实关系和共同经历，不能凭空生成推荐关系。"},
            {},
            "needs_input",
        )
    context = {
        "task": "Draft an editable recommender contact or follow-up message, never send. Only use the supplied relationship and observation. No claim of agreement unless contact_status agreed. No invented personal contact, achievements or signature. Return message in content and notes in feedback.",
        "recommender": dump(person),
        "language": data.get("language", "中文"),
        "purpose": data.get("purpose", "首次联系"),
        "applications": [
            dump(get(session, x, "application")) for x in person.data.get("application_ids", [])
        ],
    }
    output, usage, stop = await model_json(context, WritingOutput, max_tokens=4000)
    draft = create(
        session,
        "contact_draft",
        {
            "recommender_id": person.id,
            "content": output["content"],
            "notes": output["feedback"],
            "sent": False,
            "language": data.get("language", "中文"),
        },
    )
    return {"contact_draft_id": draft.id}, usage, stop


async def export_operation(session, data):
    document = get(session, data["document_id"], "document")
    template = get(session, data["template_id"], "template") if data.get("template_id") else None
    recommender = (
        get(session, document.data["recommender_id"], "recommender")
        if document.data.get("recommender_id")
        else None
    )
    if not document.data.get("content", "").strip():
        raise ValueError("文档正文为空，请先保存内容。")
    content = build_docx(session, document, template, recommender)
    row = create(
        session,
        "export",
        {
            "document_id": document.id,
            "document_revision": document.revision,
            "name": document.data["title"] + ".docx",
            "extension": ".docx",
            "size": len(content),
            "draft_status": document.data["draft_status"],
            "counts": count_text(document.data["content"]),
        },
    )
    (file_root(session) / (row.id + ".docx")).write_bytes(content)
    return {"export_id": row.id, "document_revision": document.revision}, {}, "exported"


OPERATIONS = {
    "parse": parse_operation,
    "advisor": advisor_operation,
    "discover": discovery_operation,
    "research": research_operation,
    "recommend": recommendation_operation,
    "write": writing_operation,
    "contact": contact_operation,
    "export": export_operation,
}


async def coordinator_operation(session, data):
    from .agents.coordinator import coordinate

    return await coordinate(session, data)


async def selection_operation(session, data):
    from .agents.planning import select_programs

    return await select_programs(session, data, model_json, context_trace(session, data))


async def application_operation(session, data):
    from .agents.planning import prepare_applications

    return await prepare_applications(session, data, model_json, context_trace(session, data))


OPERATIONS.update(
    coordinate=coordinator_operation,
    selection=selection_operation,
    application=application_operation,
)


async def execute_run(run_id, factory):
    if run_id in ACTIVE:
        return
    ACTIVE.add(run_id)
    from .interface_language import current_language, normalize_language

    language_token = None
    try:
        async with LIMIT:
            with factory() as session:
                run = session.get(WorkflowRun, run_id)
                if not run or run.status != "queued":
                    return
                language_token = current_language.set(
                    normalize_language(run.payload.get('interface_language'))
                )
                run.status = "running"
                run.worker = WORKER
                run.error = None
                run.usage = {}
                descriptions = {
                    "parse": "读取文件并提取可核对文字",
                    "advisor": "读取当前范围的背景与会话",
                    "discover": "联网发现实际项目并验证网页",
                    "research": "读取项目官网与相关要求页面",
                    "recommend": "根据已保存候选与偏好生成建议",
                    "write": "读取已确认且允许使用的素材与项目题目",
                    "contact": "读取真实推荐关系，起草联系内容",
                    "export": "从已保存正文生成 DOCX",
                    "coordinate": "协调项目研究、比较与材料整理",
                    "selection": "比较指定项目的官网证据与当前偏好",
                    "application": "整理真实要求与现有材料进度",
                }
                event(session, run, descriptions[run.kind])
                task = asyncio.create_task(
                    OPERATIONS[run.kind](session, {**run.payload["data"], "_run_id": run_id})
                )
                RUN_TASKS[run_id] = task
                result, usage, stop = await asyncio.wait_for(task, timeout=420)
                run.result = result
                run.usage = usage
                run.status = (
                    "needs_input"
                    if stop == "needs_input"
                    or (run.kind == "parse" and stop == "model_unavailable")
                    else "partial"
                    if (
                        (result.get("issues") and run.kind in {"discover", "research"})
                        or (
                            run.kind == "discover"
                            and (
                                result.get("shortage", 0) > 0
                                or result.get("online_status") == "unavailable"
                            )
                        )
                    )
                    else "succeeded"
                )
                if stop in {'waiting', 'partial'}:
                    run.status = stop
                run.payload = {**run.payload, "stop_reason": stop}
                event(
                    session,
                    run,
                    '子任务已保存，等待依赖完成。'
                    if run.status == 'waiting'
                    else "已保存结果，等待核对或继续。"
                    if run.status == "needs_input"
                    else "结果已持久保存。",
                )
    except LeaseLost:
        pass
    except asyncio.CancelledError:
        try:
            with factory() as session:
                stopped = session.get(WorkflowRun, run_id)
                if stopped:
                    stopped.status = "interrupted"
                    stopped.error = "执行已中断；研究检查点和已有资料仍保留。"
                    event(session, stopped, "操作已中断，已有资料保留。")
        except LeaseLost:
            pass
    except Exception as error:
        message = (
            str(error)[:400]
            if isinstance(error, ValueError)
            else "操作未完成，已有资料未覆盖；请重试或人工补充。"
        )
        if isinstance(error, asyncio.TimeoutError):
            message = "操作超时，已停止本次处理；已有资料保留，可重试。"
        key = os.getenv("DEEPSEEK_API_KEY", "")
        if key:
            message = message.replace(key, "[REDACTED]")
        try:
            with factory() as session:
                run = session.get(WorkflowRun, run_id)
                if run:
                    run.status = "failed"
                    run.error = message
                    run.result = {
                        "error_type": type(error).__name__,
                        "locations": [
                            {
                                "file": x.filename.split("/")[-1].split("\\")[-1],
                                "line": x.lineno,
                                "function": x.name,
                            }
                            for x in traceback.extract_tb(error.__traceback__)[-4:]
                        ],
                    }
                    if hasattr(error, "usage"):
                        run.usage = merge_usage(run.usage, error.usage)
                        run.result = {
                            "format_diagnostics": error.details,
                            "stop_reason": error.stop,
                        }
                    event(session, run, "任务未完成；错误原因已记录。")
        except LeaseLost:
            pass
    finally:
        if language_token is not None:
            current_language.reset(language_token)
        ACTIVE.discard(run_id)
        RUN_TASKS.pop(run_id, None)
