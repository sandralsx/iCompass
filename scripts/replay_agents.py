"""Actual process death/restart at coordinator and specialist persistence boundaries.

Synthetic public pages and model responses only. No keys or personal data are used.
Run from the project root with backend/.venv/Scripts/python.exe scripts/replay_agents.py
"""

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
CASES = [
    'graph_saved',
    'selection_model_completed',
    'selection_artifact_committed',
    'application_artifact_committed',
    'writing_model_completed',
    'writing_artifact_committed',
]


def database(path):
    from app import workflow_runs  # noqa: F401 -- register ORM/runtime models
    from app.database import Base, make_database

    engine, factory = make_database('sqlite:///' + str(path))
    Base.metadata.create_all(engine)
    return engine, factory


def seed(path, writing):
    from app.workflow_store import create
    from app.workflow_schemas import Preferences, ProgramData, DocumentData
    from app.workflow_models import WorkflowRun
    from app.task_queue import enqueue

    engine, factory = database(path)
    with factory() as s:
        create(s, 'preferences', Preferences().model_dump(mode='json'), rid='preferences')
        ids = []
        for key in ('a', 'b'):
            p = create(
                s,
                'program',
                ProgramData(
                    university='Example University ' + key,
                    title='Master ' + key,
                    official_url='https://example.edu/' + key,
                    official_domain='example.edu',
                    domain_status='known_official',
                ).model_dump(mode='json'),
            )
            ids.append(p.id)
        if writing:
            d = create(
                s,
                'document',
                DocumentData(
                    title='Synthetic CV', type='CV', content='Original content'
                ).model_dump(mode='json'),
            )
            data = {'document_id': d.id, 'action': 'revise'}
        else:
            data = {'program_ids': ids}
        s.add(
            WorkflowRun(
                id='replay-agent',
                kind='write' if writing else 'coordinate',
                fingerprint='synthetic',
                status='queued',
                payload={'data': data, 'runtime_version': 1},
            )
        )
        enqueue(s, 'replay-agent')
        s.commit()
    engine.dispose()


async def child(path, crash):
    from app import workflow_runs as runs
    from app.task_queue import claim
    from app.queue_worker import execute_lease
    from tests.fixtures.planning_models import mock_models

    assert 'app.main' not in sys.modules, 'Replay must not initialize the live HTTP application.'

    class Patches:
        def setattr(self, obj, name, value):
            setattr(obj, name, value)

    mock_models(Patches())
    original_model = runs.model_json

    async def model(context, schema, **kwargs):
        with path.with_suffix('.calls.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps({'schema': schema.__name__}) + '\n')
            f.flush()
        return await original_model(context, schema, **kwargs)

    runs.model_json = model
    original_trace = runs.context_trace

    def traced(session, data):
        emit = original_trace(session, data)

        def record(name, metadata):
            emit(name, metadata)
            run = session.get(runs.WorkflowRun, data['_run_id'])
            role = 'writing' if run.kind == 'write' else run.kind
            if crash == role + '_' + name:
                os._exit(91)

        return record

    runs.context_trace = traced
    original_event = runs.event

    def event(session, run, text):
        original_event(session, run, text)
        if crash == 'graph_saved' and run.kind == 'coordinate' and run.status == 'waiting':
            os._exit(91)

    runs.event = event
    engine, factory = database(path)
    for _ in range(25):
        lease = claim(factory, 'replay-child')
        if not lease:
            break
        await execute_lease(factory, lease)
    else:
        raise AssertionError('Task graph failed to quiesce')
    engine.dispose()


def verify(path, writing):
    from sqlalchemy import select
    from app.workflow_models import WorkflowRun, WorkflowRecord, AgentTask

    engine, factory = database(path)
    with factory() as s:
        run = s.get(WorkflowRun, 'replay-agent')
        assert run.status == 'succeeded', (run.status, run.result, run.error)
        docs = list(
            s.scalars(select(WorkflowRecord).where(WorkflowRecord.kind == 'document_requirement'))
        )
        versions = list(
            s.scalars(select(WorkflowRecord).where(WorkflowRecord.kind == 'document_version'))
        )
        tasks = list(s.scalars(select(AgentTask)))
        assert len(docs) == (0 if writing else 8)
        assert len(versions) == (1 if writing else 0)
        if writing:
            assert (
                s.get(WorkflowRecord, run.payload['data']['document_id']).data['content']
                == 'Original content'
            )
        else:
            assert len(tasks) == 4
            assert (
                len(
                    list(
                        s.scalars(
                            select(WorkflowRecord).where(WorkflowRecord.kind == 'application_brief')
                        )
                    )
                )
                == 1
            )
            assert (
                len(
                    list(
                        s.scalars(
                            select(WorkflowRecord).where(WorkflowRecord.kind == 'recommendation')
                        )
                    )
                )
                == 1
            )
        calls = [
            json.loads(line) for line in path.with_suffix('.calls.jsonl').read_text().splitlines()
        ]
        assert len(calls) == (1 if writing else 4), calls
    engine.dispose()
    return {
        'status': 'passed',
        'actual_model_requests': len(calls),
        'document_requirements': len(docs),
        'writing_versions': len(versions),
        'agent_tasks': len(tasks),
        'duplicate_artifacts': 0,
    }


def main(args):
    os.environ.pop('DEEPSEEK_API_KEY', None)
    os.environ.update(
        ICOMPASS_RESEARCH_ENGINE='harness',
        ICOMPASS_EXECUTION_MODE='queue',
        ICOMPASS_RESEARCH_TRANSPORT='local',
        PYTHONDONTWRITEBYTECODE='1',
        CATALOG_AUTO_REFRESH='0',
    )
    if args.child:
        asyncio.run(child(args.database, args.crash))
        return
    (ROOT / '.tmp').mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix='agent-replay-', dir=ROOT / '.tmp'))
    report = {
        'synthetic': True,
        'real_model_api_calls': 0,
        'public_network_calls': 0,
        'scenarios': {},
    }
    for case in CASES if args.case == 'all' else [args.case]:
        path = folder / (case + '.sqlite')
        writing = case.startswith('writing_')
        seed(path, writing)
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            '--child',
            '--database',
            str(path),
        ]
        first = subprocess.run(
            [*command, '--crash', case],
            cwd=ROOT / 'backend',
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert first.returncode == 91, (case, first.returncode, first.stderr[-3000:])
        from sqlalchemy import update
        from app.workflow_models import QueueJob

        engine, factory = database(path)
        with factory() as s:
            s.execute(update(QueueJob).where(QueueJob.status == 'leased').values(lease_until=0))
            s.commit()
        engine.dispose()
        second = subprocess.run(
            command, cwd=ROOT / 'backend', capture_output=True, text=True, timeout=60
        )
        assert second.returncode == 0, (case, second.stderr[-3000:])
        report['scenarios'][case] = verify(path, writing)
        print(case + ': passed', flush=True)
    (folder / 'report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print(str(folder / 'report.json'), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--child', action='store_true')
    parser.add_argument('--database', type=Path)
    parser.add_argument('--crash', default='')
    parser.add_argument('--case', choices=['all', *CASES], default='all')
    main(parser.parse_args())
