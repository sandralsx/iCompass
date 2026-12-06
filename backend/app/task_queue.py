"""SQLite durable delivery with expiring leases and transaction fencing.

Delivery is at least once. Research uses checkpoints and a transactional commit receipt;
other legacy operations require manual review after a worker dies mid-operation.
"""

import os
import time
import uuid
from dataclasses import dataclass

from sqlalchemy import event, or_, select, update

from .models import now_iso
from .workflow_models import QueueJob, WorkflowRun

LEASE_SECONDS = 30
MAX_RECOVERIES = 10


class LeaseLost(Exception):
    pass


@dataclass(frozen=True)
class Lease:
    run_id: str
    token: str
    worker: str


def queued_mode():
    return os.getenv('ICOMPASS_EXECUTION_MODE', 'inline') == 'queue'


def resumable(run):
    return (
        run.kind in {'coordinate', 'selection', 'application'}
        or (run.kind == 'write' and run.payload.get('runtime_version') == 1)
        or (
            run.kind == 'research' and os.getenv('ICOMPASS_RESEARCH_ENGINE', 'harness') == 'harness'
        )
    )


def enqueue(session, run_id):
    job = session.get(QueueJob, run_id)
    if job is None:
        session.add(QueueJob(run_id=run_id))
    else:
        job.status, job.lease_token, job.lease_until = 'ready', None, 0
        job.worker, job.attempts, job.updated_at = None, 0, now_iso()


def claim(factory, worker, *, now=None):
    clock = time.time() if now is None else now
    with factory() as session:
        from .agents.coordinator import advance_graphs

        # A parent can die after committing its graph but before finish() releases
        # the lease. Normalize it before dependency scheduling in the same poll.
        session.execute(
            update(QueueJob)
            .where(
                QueueJob.status == 'leased',
                QueueJob.lease_until < clock,
                QueueJob.run_id.in_(
                    select(WorkflowRun.id).where(
                        WorkflowRun.kind == 'coordinate', WorkflowRun.status == 'waiting'
                    )
                ),
            )
            .values(status='waiting', lease_token=None, lease_until=0)
        )
        advance_graphs(session)
        session.commit()
        jobs = session.scalars(
            select(QueueJob)
            .where(
                or_(
                    QueueJob.status == 'ready',
                    (QueueJob.status == 'leased') & (QueueJob.lease_until < clock),
                )
            )
            .order_by(QueueJob.updated_at, QueueJob.run_id)
            .limit(20)
        ).all()
        for job in jobs:
            prior_token, prior_status = job.lease_token, job.status
            expired = prior_status == 'leased'
            exhausted = job.attempts >= MAX_RECOVERIES
            token = uuid.uuid4().hex
            changed = session.execute(
                update(QueueJob)
                .where(
                    QueueJob.run_id == job.run_id,
                    QueueJob.status == prior_status,
                    QueueJob.lease_token == prior_token,
                    QueueJob.lease_until == job.lease_until,
                )
                .values(
                    status='leased',
                    lease_token=token,
                    worker=worker,
                    lease_until=clock + LEASE_SECONDS,
                    attempts=QueueJob.attempts + 1,
                    updated_at=now_iso(),
                )
                .execution_options(synchronize_session=False)
            )
            if changed.rowcount != 1:
                session.rollback()
                continue
            session.refresh(job)
            run = session.get(WorkflowRun, job.run_id)
            if run and run.status == 'waiting' and run.kind == 'coordinate':
                job.status, job.lease_token, job.lease_until = 'waiting', None, 0
                session.commit()
                continue
            if not run or run.status not in {'queued', 'running'}:
                job.status = 'cancelled' if run and run.status == 'interrupted' else 'done'
                session.commit()
                continue
            if exhausted or (expired and not resumable(run)):
                job.status, job.lease_token = 'needs_retry', None
                run.status, run.error = (
                    'interrupted',
                    'Worker中断；该操作需要核对已保存结果后手动重试。',
                )
                session.commit()
                continue
            run.status, run.worker, run.error = 'queued', worker, None
            if expired:
                run.events = [
                    *run.events,
                    {'at': now_iso(), 'text': '正在从已保存的任务状态恢复。'},
                ]
            session.commit()
            return Lease(job.run_id, token, worker)
    return None


def heartbeat(factory, lease):
    now = time.time()
    with factory() as session:
        result = session.execute(
            update(QueueJob)
            .where(
                QueueJob.run_id == lease.run_id,
                QueueJob.status == 'leased',
                QueueJob.lease_token == lease.token,
                QueueJob.lease_until > now,
            )
            .values(lease_until=now + LEASE_SECONDS, updated_at=now_iso())
        )
        session.commit()
        return result.rowcount == 1


def fenced_factory(factory, lease):
    """Check ownership inside each business transaction, including its side effects."""

    def guarded():
        session = factory()

        @event.listens_for(session, 'before_commit')
        def fence(transaction):
            now = time.time()
            result = transaction.execute(
                update(QueueJob)
                .where(
                    QueueJob.run_id == lease.run_id,
                    QueueJob.status == 'leased',
                    QueueJob.lease_token == lease.token,
                    QueueJob.lease_until > now,
                )
                .values(lease_until=now + LEASE_SECONDS, updated_at=now_iso())
            )
            if result.rowcount != 1:
                raise LeaseLost('Worker lease was revoked or expired.')

        return session

    return guarded


def finish(factory, lease):
    with factory() as session:
        now = time.time()
        locked = session.execute(
            update(QueueJob)
            .where(
                QueueJob.run_id == lease.run_id,
                QueueJob.status == 'leased',
                QueueJob.lease_token == lease.token,
                QueueJob.lease_until > now,
            )
            .values(updated_at=now_iso())
        )
        if locked.rowcount != 1:
            session.rollback()
            return
        job = session.get(QueueJob, lease.run_id)
        run = session.get(WorkflowRun, lease.run_id)
        if run and run.status in {'running', 'queued', 'interrupted'}:
            recover = resumable(run)
            job.status = 'ready' if recover else 'needs_retry'
            run.status = 'queued' if recover else 'interrupted'
        elif run and run.status == 'waiting':
            job.status = 'waiting'
        else:
            job.status = 'done'
        job.lease_token, job.lease_until, job.updated_at = None, 0, now_iso()
        session.commit()


def cancel(session, run_id):
    job = session.get(QueueJob, run_id)
    if job:
        job.status, job.lease_token, job.lease_until = 'cancelled', None, 0
        job.updated_at = now_iso()
