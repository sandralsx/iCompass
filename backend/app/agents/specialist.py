"""Shared bounded runtime, input guard and transactional artifact receipt."""

import copy
from ..agent_runtime.contracts import TaskSpec, RuntimeBudget, NoArguments, ValidationResult
from ..agent_runtime.models import RunCheckpoint
from ..agent_runtime.runner import RuntimeHarness, ToolRegistry, ToolSpec
from ..business_skills.loader import load_skill
from ..workflow_store import fingerprint
from ..models import now_iso
from .evidence_bindings import VERSION as EVIDENCE_VERSION


async def run_specialist(
    session,
    data,
    *,
    agent,
    skill_name,
    tool_name,
    context,
    work,
    model,
    trace,
    context_tokens=60000,
):
    skill = load_skill(skill_name)
    rid = data['_run_id']
    cp = session.get(RunCheckpoint, rid)
    saved = copy.deepcopy(cp.state) if cp else {}
    # A committed receipt acknowledges a finished operation; it never rewrites
    # today's facts or body, even if the user edited inputs after that commit.
    if saved.get('receipt'):
        trace('artifact_commit_reused', {'agent': agent})
        return (
            saved['receipt']['result'],
            saved.get('runtime', {}).get('usage', {}),
            saved['receipt']['stop'],
        )
    initial = context()

    def input_signature(value):
        return fingerprint(
            {
                'version': 1,
                'skill': skill['content_hash'],
                'evidence_version': EVIDENCE_VERSION,
                'input': value,
            }
        )

    signature = input_signature(initial)
    if cp and (cp.version != 1 or cp.signature != signature):
        raise ValueError('资料或业务规则已更新，请重新开始任务，使用最新版资料。')
    if not cp:
        cp = RunCheckpoint(run_id=rid, signature=signature, state={})
        session.add(cp)
    receipt = saved.get('receipt')

    def save(state):
        cp.state = {'runtime': state, 'receipt': receipt}
        cp.updated_at = now_iso()
        session.commit()

    task = TaskSpec(
        run_id=rid,
        agent=agent,
        skill=skill_name,
        goal=skill['success_rule'],
        allowed_tools=[tool_name] if tool_name in skill['requested_tools'] else [],
        budget=RuntimeBudget(
            max_steps=2,
            max_model_calls=2,
            max_seconds=300,
            context_tokens=context_tokens,
            total_tokens=160000,
        ),
    )

    failure = None

    async def handler(_):
        nonlocal receipt
        nonlocal failure
        try:
            result, stop = await work(runtime, initial, skill)
        except ValueError as error:
            failure = error
            raise
        # Every artifact write made by work() remains uncommitted until this receipt.
        # Re-read current inputs under a write lock before the final guard/commit.
        from sqlalchemy import update

        session.execute(
            update(RunCheckpoint).where(RunCheckpoint.run_id == rid).values(updated_at=now_iso())
        )
        session.expire_all()
        if input_signature(context()) != signature:
            session.rollback()
            raise ValueError('输入在生成期间已更新，请使用最新资料重新生成。')
        receipt = {'result': result, 'stop': stop}
        save(runtime.snapshot())
        trace('artifact_committed', {'agent': agent, 'needs_input': stop == 'needs_input'})
        return {'committed': True}

    registry = ToolRegistry([ToolSpec(tool_name, NoArguments, handler, skill['success_rule'])])
    runtime = RuntimeHarness(task, registry, model, trace, save, saved.get('runtime'))
    trace(
        'skill_loaded',
        {'name': skill['name'], 'version': skill['version'], 'content_hash': skill['content_hash']},
    )

    async def decide(_):
        return {'action': 'finish'} if receipt else {'action': 'tool', 'tool': tool_name}

    await runtime.run(
        decide,
        lambda: ValidationResult(
            complete=bool(receipt), issues=[] if receipt else ['artifact_not_committed']
        ),
    )
    if not receipt:
        if failure is not None:
            raise failure
        raise ValueError('结果未通过业务校验或执行预算；请检查任务记录并重试。')
    return receipt['result'], runtime.usage, receipt['stop']
