"""Deterministic task-graph coordinator. Never waits inside a worker lease."""

from pydantic import Field
from sqlalchemy import select, update
from ..agent_runtime.contracts import Strict
from ..agent_runtime.models import RunCheckpoint
from ..models import now_iso
from ..workflow_models import AgentTask, WorkflowRun, QueueJob
from ..workflow_store import get, fingerprint

TERMINAL = {'succeeded', 'partial', 'failed', 'needs_input', 'interrupted'}
SPECIALISTS = {'selection', 'application', 'write'}


class CoordinatorInput(Strict):
    program_ids: list[str] = Field(min_length=1, max_length=6)


def tasks(session, parent_id):
    return list(
        session.scalars(
            select(AgentTask).where(AgentTask.parent_id == parent_id).order_by(AgentTask.task_key)
        )
    )


def validate_scope(session, data):
    value = CoordinatorInput.model_validate(data)
    if len(set(value.program_ids)) != len(value.program_ids):
        raise ValueError('项目列表不能重复。')
    for pid in value.program_ids:
        program = get(session, pid, 'program')
        if program.data.get('domain_status') not in {'known_official', 'user_confirmed'}:
            raise ValueError('请先确认所选项目的学校官网域名。')
    return value.model_dump()


def child(session, parent, key, agent, data, dependencies):
    row = WorkflowRun(
        kind=agent,
        fingerprint=fingerprint([parent.id, key]),
        payload={
            'data': data,
            'coordinator_id': parent.id,
            'interface_language': parent.payload.get('interface_language', 'zh-CN'),
        },
        status='blocked' if dependencies else 'queued',
        events=[{'at': now_iso(), 'text': '等待依赖任务。' if dependencies else '子任务已排队。'}],
    )
    session.add(row)
    session.flush()
    session.add(
        AgentTask(
            run_id=row.id, parent_id=parent.id, task_key=key, agent=agent, dependencies=dependencies
        )
    )
    session.add(QueueJob(run_id=row.id, status='blocked' if dependencies else 'ready'))
    return row.id


async def coordinate(session, data):
    parent = session.get(WorkflowRun, data['_run_id'])
    rows = tasks(session, parent.id)
    if not rows:
        scope = validate_scope(session, {k: v for k, v in data.items() if k != '_run_id'})
        research = [
            child(session, parent, 'research:' + pid, 'research', {'program_id': pid}, [])
            for pid in scope['program_ids']
        ]
        selection = child(
            session,
            parent,
            'selection',
            'selection',
            {'program_ids': scope['program_ids']},
            research,
        )
        child(
            session,
            parent,
            'application',
            'application',
            {'program_ids': scope['program_ids']},
            [selection],
        )
        return {'program_ids': scope['program_ids']}, {}, 'waiting'
    children = [session.get(WorkflowRun, t.run_id) for t in rows]
    if any(r.status not in TERMINAL for r in children):
        return parent.result, {}, 'waiting'
    result = {
        'program_ids': parent.payload['data']['program_ids'],
        'tasks': [
            {
                'run_id': r.id,
                'agent': r.kind,
                'status': r.status,
                'result': r.result,
                'error': r.error,
            }
            for r in children
        ],
        'issues': [
            {'run_id': r.id, 'status': r.status} for r in children if r.status != 'succeeded'
        ],
    }
    usage = {}
    for r in children:
        for key, value in r.usage.items():
            if isinstance(value, (int, float)):
                usage[key] = usage.get(key, 0) + value
    return result, usage, 'partial' if result['issues'] else 'completed'


def advance_graphs(session):
    """SQLite serializes the writer lock; re-read state after acquiring it.

    Dependency completion admits partial evidence. Specialists preserve unknowns;
    they never treat a failed researcher as successful evidence.
    """
    ids = list(session.scalars(select(QueueJob.run_id).where(QueueJob.status == 'waiting')))
    for parent_id in ids:
        locked = session.execute(
            update(QueueJob)
            .where(QueueJob.run_id == parent_id, QueueJob.status == 'waiting')
            .values(updated_at=now_iso())
        )
        if locked.rowcount != 1:
            continue
        session.expire_all()
        parent = session.get(WorkflowRun, parent_id)
        if not parent or parent.status != 'waiting':
            continue
        children = tasks(session, parent_id)
        for t in children:
            row = session.get(WorkflowRun, t.run_id)
            if row.status == 'blocked' and all(
                session.get(WorkflowRun, rid).status in TERMINAL for rid in t.dependencies
            ):
                row.status = 'queued'
                session.get(QueueJob, row.id).status = 'ready'
        if children and all(
            session.get(WorkflowRun, t.run_id).status in TERMINAL for t in children
        ):
            parent.status = 'queued'
            session.get(QueueJob, parent_id).status = 'ready'
        session.flush()


def stop_graph(session, parent_id):
    from ..task_queue import cancel

    for t in tasks(session, parent_id):
        run = session.get(WorkflowRun, t.run_id)
        if run.status in {'blocked', 'queued', 'running', 'waiting'}:
            run.status = 'interrupted'
            run.error = '协调任务已停止。'
            cancel(session, run.id)


def retry_graph(session, parent_id):
    """Keep successful research receipts; regenerate downstream proposals."""
    from ..task_queue import enqueue

    for t in tasks(session, parent_id):
        run = session.get(WorkflowRun, t.run_id)
        if t.agent == 'research' and run.status == 'succeeded':
            continue
        cp = session.get(RunCheckpoint, run.id)
        if cp and (t.agent != 'research' or run.status in {'partial', 'needs_input', 'failed'}):
            session.delete(cp)
        run.status = 'blocked' if t.dependencies else 'queued'
        run.error = None
        run.result = {}
        run.usage = {}
        enqueue(session, run.id)
        session.get(QueueJob, run.id).status = 'blocked' if t.dependencies else 'ready'


def graph_json(session, parent_id):
    return [
        {
            'run_id': t.run_id,
            'agent': t.agent,
            'dependencies': t.dependencies,
            'status': session.get(WorkflowRun, t.run_id).status,
            'result': session.get(WorkflowRun, t.run_id).result,
            'error': session.get(WorkflowRun, t.run_id).error,
        }
        for t in tasks(session, parent_id)
    ]
