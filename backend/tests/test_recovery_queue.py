"""Lease races, fencing, restart-safe delivery and checkpoint input boundaries."""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.database import Base, make_database
from app.workflow_models import WorkflowRun, WorkflowRecord, QueueJob
from app.agent_runtime.models import RunCheckpoint
from app.task_queue import claim, enqueue, cancel, fenced_factory, heartbeat, finish, LeaseLost
from app.queue_worker import execute_lease
from app.workflow_store import create
from app.workflow_schemas import Preferences, ProgramData
from app.agents.research import run_research
from app.identity import IdentityStore
from .test_workflow import client as client, state, program, runs


@pytest.fixture
def queue_db(tmp_path, monkeypatch):
    monkeypatch.setenv('ICOMPASS_RESEARCH_ENGINE', 'harness')
    engine, factory = make_database('sqlite:///' + str(tmp_path / 'queue.db'))
    Base.metadata.create_all(engine)
    yield factory
    engine.dispose()


def queued(factory, kind='research'):
    with factory() as session:
        row = WorkflowRun(kind=kind, fingerprint='fixture', payload={'data': {}}, status='queued')
        session.add(row)
        session.flush()
        enqueue(session, row.id)
        session.commit()
        return row.id


def test_two_workers_claim_once_and_expired_worker_cannot_commit(queue_db):
    rid = queued(queue_db)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leases = list(pool.map(lambda worker: claim(queue_db, worker), ['worker-a', 'worker-b']))
    assert sum(lease is not None for lease in leases) == 1
    old = next(lease for lease in leases if lease)
    with queue_db() as session:
        session.get(QueueJob, rid).lease_until = 0
        session.commit()
    new = claim(queue_db, 'worker-new')
    assert new and new.token != old.token
    finish(queue_db, old)
    with pytest.raises(LeaseLost):
        with fenced_factory(queue_db, old)() as session:
            create(session, 'material', {'title': 'Must roll back'}, rid='invalid-write')
            session.commit()
    with queue_db() as session:
        assert session.get(WorkflowRecord, 'invalid-write') is None
        assert session.get(QueueJob, rid).lease_token == new.token
    assert not heartbeat(queue_db, old) and heartbeat(queue_db, new)


def test_user_stop_revokes_in_flight_worker(queue_db):
    rid = queued(queue_db)
    lease = claim(queue_db, 'worker')
    with queue_db() as session:
        session.get(WorkflowRun, rid).status = 'interrupted'
        cancel(session, rid)
        session.commit()
    assert claim(queue_db, 'other') is None and not heartbeat(queue_db, lease)
    with pytest.raises(LeaseLost):
        with fenced_factory(queue_db, lease)() as session:
            create(session, 'material', {'title': 'Late result'}, rid='late-write')
            session.commit()
    with queue_db() as session:
        assert session.get(WorkflowRecord, 'late-write') is None


def test_legacy_writing_or_edits_require_manual_review_after_crash(queue_db):
    rid = queued(queue_db, 'advisor')
    assert claim(queue_db, 'old')
    with queue_db() as session:
        session.get(QueueJob, rid).lease_until = 0
        session.get(WorkflowRun, rid).status = 'running'
        session.commit()
    assert claim(queue_db, 'new') is None
    with queue_db() as session:
        assert session.get(QueueJob, rid).status == 'needs_retry'
        assert session.get(WorkflowRun, rid).status == 'interrupted'


def test_changed_research_input_refuses_old_checkpoint(queue_db):
    async def forbidden(*args, **kwargs):
        raise AssertionError('Stale checkpoint must fail before external calls')

    with queue_db() as session:
        create(session, 'preferences', Preferences().model_dump(mode='json'), rid='preferences')
        p = create(
            session,
            'program',
            ProgramData(
                university='Example', title='New title', official_url='https://example.edu/p'
            ).model_dump(mode='json'),
        )
        session.add(RunCheckpoint(run_id='stale', signature='old-input', state={'page_ids': []}))
        session.commit()
        with pytest.raises(ValueError, match='重新开始'):
            asyncio.run(
                run_research(
                    session, {'program_id': p.id, '_run_id': 'stale'}, forbidden, forbidden
                )
            )
        assert not list(
            session.scalars(select(WorkflowRecord).where(WorkflowRecord.kind == 'source'))
        )


def test_graceful_worker_shutdown_releases_research_for_resume(queue_db, monkeypatch):
    rid = queued(queue_db)
    lease = claim(queue_db, 'worker')

    async def scenario():
        entered = asyncio.Event()

        async def waiting(session, data):
            entered.set()
            await asyncio.Event().wait()

        monkeypatch.setitem(runs.OPERATIONS, 'research', waiting)
        worker = asyncio.create_task(execute_lease(queue_db, lease))
        await asyncio.wait_for(entered.wait(), 3)
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker

    asyncio.run(scenario())
    with queue_db() as session:
        assert session.get(QueueJob, rid).status == 'ready'
        assert session.get(WorkflowRun, rid).status == 'queued'


def test_api_enqueues_atomically_and_survives_api_restart(client, monkeypatch):
    monkeypatch.setenv('ICOMPASS_EXECUTION_MODE', 'queue')
    monkeypatch.setenv('ICOMPASS_RESEARCH_ENGINE', 'harness')
    state(client)
    p = program(client, 'queued')
    calls = []
    quotes = {
        'SOP': 'A statement of purpose is required.',
        'CV': 'A CV is required.',
        'academic_letter': 'Two reference letters are required.',
        'transcripts': 'Official transcripts are required.',
    }

    async def page(url, **kwargs):
        return {
            'url': url,
            'title': 'Official admissions',
            'text': ' '.join(quotes.values()),
            'links': [],
        }

    async def model(context, schema, **kwargs):
        calls.append(schema.__name__)
        return (
            {
                'fields': {},
                'requirements': [],
                'intakes': [],
                'summary': 'Verified',
                'document_requirements': [
                    {
                        'type': typ,
                        'title': typ,
                        'prompt': quote,
                        'source_url': p['data']['official_url'],
                        'quote': quote,
                        'necessity': 'required',
                    }
                    for typ, quote in quotes.items()
                ],
            },
            {'input_tokens': 10},
            'stop',
        )

    monkeypatch.setattr(runs, 'fetch_page', page)
    monkeypatch.setattr(runs, 'model_json', model)
    payload = {
        'kind': 'research',
        'data': {'program_id': p['id'], 'purpose': 'materials'},
        'request_id': 'durable-api',
    }
    first = client.post('/api/v1/workflow/runs', json=payload).json()
    assert first['status'] == 'queued' and calls == []
    assert client.post('/api/v1/workflow/runs', json=payload).json()['id'] == first['id']
    workspace = client.get('/api/v1/auth/session').json()['workspace_id']
    reopened = IdentityStore(client.app.state.engine, seed=False)
    try:
        factory = reopened.workspace_factory(workspace)
        with factory() as session:
            assert session.get(WorkflowRun, first['id']).status == 'queued'
            assert session.get(QueueJob, first['id']).status == 'ready'
        lease = claim(factory, 'independent-worker')
        asyncio.run(execute_lease(factory, lease))
        assert client.get('/api/v1/workflow/runs/' + first['id']).json()['status'] == 'succeeded'
        execution = client.get('/api/v1/workflow/runs/' + first['id'] + '/execution').json()
        assert execution['delivery']['status'] == 'done' and execution['checkpoint']['committed']
        assert calls == ['ResearchExtractionOutput']
    finally:
        reopened.close()


def test_real_independent_worker_consumes_an_offline_export(client, monkeypatch, tmp_path):
    from .test_workflow import add

    monkeypatch.setenv('ICOMPASS_EXECUTION_MODE', 'queue')
    state(client)
    document = add(
        client,
        'document',
        {'title': 'Offline worker fixture', 'type': 'CV', 'content': 'A saved, synthetic CV.'},
    )
    response = client.post(
        '/api/v1/workflow/runs', json={'kind': 'export', 'data': {'document_id': document['id']}}
    )
    assert response.status_code == 200, response.text
    run = response.json()
    assert run['status'] == 'queued'
    db_path = Path(client.app.state.engine.url.database).resolve()
    env = {
        **os.environ,
        'DATABASE_URL': 'sqlite:///' + str(db_path),
        'CATALOG_DATABASE_URL': 'sqlite:///'
        + str(db_path.with_name(db_path.stem + '-catalog.sqlite')),
        'PYTHONDONTWRITEBYTECODE': '1',
    }
    env.pop('DEEPSEEK_API_KEY', None)
    with (tmp_path / 'worker.log').open('w', encoding='utf-8') as log:
        worker = subprocess.Popen(
            [sys.executable, '-m', 'app.queue_worker'],
            env=env,
            cwd=Path(__file__).resolve().parents[1],
            stdout=log,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
        )
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                current = client.get('/api/v1/workflow/runs/' + run['id']).json()
                if current['status'] not in {'queued', 'running'}:
                    break
                assert worker.poll() is None, 'Worker exited before consuming its job'
                time.sleep(0.1)
            assert current['status'] == 'succeeded', current
            assert current['result']['export_id']
            execution = client.get('/api/v1/workflow/runs/' + run['id'] + '/execution').json()
            assert execution['delivery']['attempts'] == 1
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=8)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=8)
