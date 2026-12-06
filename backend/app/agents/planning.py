"""Two specialists with separate contexts, contracts and tool allowlists."""

from typing import Literal
from pydantic import Field
from sqlalchemy import select
from ..agent_runtime.contracts import Strict
from ..workflow_models import WorkflowRun, WorkflowRecord, AgentTask
from ..workflow_store import get, records, dump, create, change, fingerprint
from ..workflow_matching import preference_checks
from ..advising import state_data
from .specialist import run_specialist
from .grounding import EvidenceClaim, validate_claims
from ..agent_runtime.errors import ContractViolation
from ..context.builder import evidence_excerpt
from .evidence_bindings import VERSION as EVIDENCE_VERSION


class ComparisonItem(Strict):
    program_id: str
    reason: str = Field(min_length=1, max_length=2500)
    unknowns: list[str] = Field(default_factory=list, max_length=12)
    source_ids: list[str] = Field(default_factory=list, max_length=30)
    claims: list[EvidenceClaim] = Field(default_factory=list, max_length=12)


class SelectionOutput(Strict):
    items: list[ComparisonItem] = Field(min_length=1, max_length=6)


class PreparationTask(Strict):
    requirement_id: str
    action: Literal['prepare', 'review', 'ask']
    note: str = Field(min_length=1, max_length=2000)


class ApplicationOutput(Strict):
    tasks: list[PreparationTask] = Field(default_factory=list, max_length=180)


def collaborators(session, data, agent):
    current = session.get(AgentTask, data['_run_id'])
    if not current:
        raise ValueError('专业任务只能由协调器创建。')
    return [
        session.get(WorkflowRun, t.run_id)
        for t in session.scalars(
            select(AgentTask).where(
                AgentTask.parent_id == current.parent_id, AgentTask.agent == agent
            )
        )
    ]


def save_latest(session, kind, key, value):
    rid = fingerprint({'artifact_kind': kind, 'scope': key})
    row = session.get(WorkflowRecord, rid)
    return (
        change(session, row, value, reason='latest_agent_result')
        if row
        else create(session, kind, value, rid=rid)
    )


def selection_context(session, data):
    researchers = {
        r.payload['data']['program_id']: r for r in collaborators(session, data, 'research')
    }
    programs = []
    for pid in data['program_ids']:
        p = get(session, pid, 'program')
        r = researchers[pid]
        allowed = (
            set(r.result.get('source_ids', [])) if r.status in {'succeeded', 'partial'} else set()
        )
        cells = {
            k: v
            for k, v in p.data.get('fields', {}).items()
            if set(v.get('source_ids', [])) & allowed
        }
        requirements = [
            v for v in p.data.get('requirements', []) if set(v.get('source_ids', [])) & allowed
        ]
        programs.append(
            {
                'id': pid,
                'revision': p.revision,
                'university': p.data['university'],
                'title': p.data['title'],
                'country': p.data.get('country'),
                'city': p.data.get('city', ''),
                'fields': cells,
                'requirements': requirements,
                'constraint_checks': preference_checks(
                    p, get(session, 'preferences', 'preferences').data
                ),
                'research': {'run_id': r.id, 'status': r.status, 'source_ids': sorted(allowed)},
                'sources': [
                    {
                        'id': sid,
                        'url': get(session, sid, 'source').data['url'],
                        'excerpt': evidence_excerpt(
                            get(session, sid, 'source').data.get('text', ''),
                            max(400, 5000 // max(1, len(allowed))),
                        ),
                    }
                    for sid in sorted(allowed)
                ],
            }
        )
    return {
        'profile': state_data(session)['standard_profile'],
        'preferences': get(session, 'preferences', 'preferences').data,
        'programs': programs,
    }


async def select_programs(session, data, model, trace):
    async def work(runtime, context, skill):
        if not any(p['sources'] for p in context['programs']):
            return {
                'needs_input': '所选项目均没有本次研究成功保存的官网证据，请先完成研究。'
            }, 'needs_input'
        scoped = {p['id']: p for p in context['programs']}
        pages = {
            s['id']: get(session, s['id'], 'source').data
            for p in scoped.values()
            for s in p['sources']
        }
        feedback = {}
        for attempt in range(2):
            output = await runtime.call_model(
                {'task': skill['instructions'], **context, **feedback},
                SelectionOutput,
                max_tokens=8000,
            )
            try:
                ids = [i['program_id'] for i in output['items']]
                if len(set(ids)) != len(ids) or set(ids) != set(scoped):
                    raise ContractViolation('incomplete_program_coverage')
                claims = {
                    i['program_id']: validate_claims(i, scoped[i['program_id']], pages)
                    for i in output['items']
                }
                break
            except ContractViolation as error:
                trace(
                    'output_rejected',
                    {'agent': 'selection', 'code': error.code, 'attempt': attempt + 1},
                )
                if attempt:
                    raise
                feedback = {
                    'validation_feedback': {
                        'code': error.code,
                        'instruction': 'Repair using only the supplied program/source IDs and exact contiguous source quotes. Put factual findings in claims. Never invent a quote or a number.',
                    }
                }
        for item in output['items']:
            p = scoped[item['program_id']]
            item['claims'] = claims[item['program_id']]
            item.update(p['constraint_checks'])
            item['research_status'] = p['research']['status']
            item['sources'] = [
                {'id': s['id'], 'url': s['url']}
                for s in p['sources']
                if s['id'] in item['source_ids']
            ]
        row = save_latest(
            session,
            'recommendation',
            sorted(data['program_ids']),
            {
                'items': output['items'],
                'requested': len(scoped),
                'actual': len(scoped),
                'shortage': '',
                'basis': '本次官网研究与当前背景、偏好；硬条件由规则核对，解释由模型生成。',
                'scope': 'coordinator',
                'evidence_checker_version': EVIDENCE_VERSION,
                'stale': False,
                'preference_revision': get(session, 'preferences', 'preferences').revision,
                'research_run_ids': [p['research']['run_id'] for p in context['programs']],
            },
        )
        return {'recommendation_id': row.id, 'items': output['items']}, 'completed'

    return await run_specialist(
        session,
        data,
        agent='selection',
        skill_name='compare-programs',
        tool_name='prepare_comparison',
        context=lambda: selection_context(session, data),
        work=work,
        model=model,
        trace=trace,
    )


def application_context(session, data):
    from ..workflow_materials import material_state

    selection = collaborators(session, data, 'selection')[0]
    researchers = collaborators(session, data, 'research')
    doc_ids = {
        rid
        for r in researchers
        if r.status in {'succeeded', 'partial'}
        for rid in r.result.get('document_requirement_ids', [])
    }
    requirements = [dump(get(session, rid, 'document_requirement')) for rid in sorted(doc_ids)]
    applications = [
        {'application_id': a.id, **material_state(session, a)}
        for a in records(session, 'application')
        if a.data['program_id'] in data['program_ids'] and not a.data.get('archived')
    ]
    # No private prose, personal profile, conversations or document bodies in this role.
    return {
        'program_ids': data['program_ids'],
        'requirements': requirements,
        'applications': applications,
        'comparison_artifact_id': selection.result.get('recommendation_id'),
        'comparison_status': selection.status,
    }


async def prepare_applications(session, data, model, trace):
    async def work(runtime, context, skill):
        if not context['requirements']:
            return {
                'needs_input': '尚无本次研究验证的真实材料要求；请补充官网证据。'
            }, 'needs_input'
        output = await runtime.call_model(
            {'task': skill['instructions'], **context}, ApplicationOutput, max_tokens=7000
        )
        supplied = {r['id']: r for r in context['requirements']}
        ids = [t['requirement_id'] for t in output['tasks']]
        if len(set(ids)) != len(ids) or set(ids) != set(supplied):
            raise ValueError('材料整理必须覆盖全部真实要求，不能新增或遗漏。')
        for task in output['tasks']:
            task['requirement'] = supplied[task['requirement_id']]['data']
        row = save_latest(
            session,
            'application_brief',
            sorted(data['program_ids']),
            {**context, 'tasks': output['tasks'], 'proposal_only': True},
        )
        return {'application_brief_id': row.id, 'requirement_count': len(ids)}, 'completed'

    return await run_specialist(
        session,
        data,
        agent='application',
        skill_name='prepare-application',
        tool_name='prepare_material_plan',
        context=lambda: application_context(session, data),
        work=work,
        model=model,
        trace=trace,
    )
