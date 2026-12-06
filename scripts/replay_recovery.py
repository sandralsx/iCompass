"""Deterministic fault replay in fresh databases; never calls a network/model API.

Run from the project root: backend/.venv/Scripts/python.exe scripts/replay_recovery.py
Child processes terminate abruptly at real persistence boundaries, then restart.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
HOME = 'https://example.edu/masters'
APPLY = HOME + '/apply'
RUN_ID = 'replay-research'
QUOTES = {
    'SOP': 'A statement of purpose of 1 page is required.',
    'CV': 'A current CV is required.',
    'academic_letter': 'Two reference letters are required.',
    'transcripts': 'Transcripts from all attended universities are required.',
}


def database(path):
    from app import workflow_runs  # Register all business/runtime models.  # noqa: F401 -- register ORM/runtime models
    from app.database import Base, make_database

    engine, factory = make_database('sqlite:///' + str(path))
    Base.metadata.create_all(engine)
    return engine, factory


def seed(path):
    from app.workflow_store import create
    from app.workflow_schemas import Preferences, ProgramData
    from app.workflow_models import WorkflowRun
    from app.task_queue import enqueue

    engine, factory = database(path)
    with factory() as session:
        create(session, 'preferences', Preferences().model_dump(mode='json'), rid='preferences')
        program = create(
            session,
            'program',
            ProgramData(
                university='Example University',
                title='Master of Computing',
                official_url=HOME,
                official_domain='example.edu',
                domain_status='known_official',
            ).model_dump(mode='json'),
        )
        session.add(
            WorkflowRun(
                id=RUN_ID,
                kind='research',
                fingerprint='replay',
                status='queued',
                payload={'data': {'program_id': program.id, 'purpose': 'materials'}},
            )
        )
        enqueue(session, RUN_ID)
        session.commit()
    engine.dispose()


async def child(path, crash, transport):
    from sqlalchemy import event
    from app import workflow_runs as runs
    from app.workflow_models import WorkflowRecord
    from app.agent_runtime.models import RuntimeTrace
    from app.agent_runtime.contracts import AgentDecision
    from app.task_queue import claim
    from app.queue_worker import execute_lease

    engine, factory = database(path)
    ledger = path.with_suffix('.calls.jsonl')

    def record(kind, value):
        with ledger.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'kind': kind, 'value': value}) + '\n')
            stream.flush()

    async def page(url, **kwargs):
        record('fetch', url)
        return {
            'url': url,
            'title': 'Application requirements',
            'text': 'Example University Master of Computing. '
            + (' '.join(QUOTES.values()) if url == APPLY else 'See application requirements.'),
            'links': [APPLY] if url == HOME else [],
        }

    async def model(context, schema, **kwargs):
        record('model', schema.__name__)
        if schema is AgentDecision:
            return (
                {'action': 'tool', 'tool': 'read_official_page', 'arguments': {'url': APPLY}},
                {'input_tokens': 10},
                'stop',
            )
        docs = (
            [
                {
                    'type': typ,
                    'title': typ,
                    'prompt': quote,
                    'necessity': 'required',
                    'source_url': APPLY,
                    'quote': quote,
                    **({'limit': 1, 'unit': 'pages'} if typ == 'SOP' else {}),
                }
                for typ, quote in QUOTES.items()
            ]
            if len(context['pages']) == 2
            else []
        )
        return (
            {
                'fields': {},
                'requirements': [],
                'document_requirements': docs,
                'intakes': [],
                'summary': 'Verified public fixture.',
            },
            {'input_tokens': 20},
            'stop',
        )

    runs.model_json, runs.fetch_page = model, page
    if transport == 'mcp':
        from app.agents import research
        from app.research_mcp.client import OfficialMCPReader

        class FixtureMCPReader(OfficialMCPReader):
            def parameters(self, scope_file):
                params = super().parameters(scope_file)
                return params.model_copy(
                    update={
                        'args': [
                            str(ROOT / 'backend/tests/fixtures/mcp_research_server.py'),
                            '--scope',
                            str(scope_file),
                            '--ledger',
                            str(ledger),
                        ]
                    }
                )

        research.OfficialMCPReader = FixtureMCPReader
    if crash == 'before_artifact_commit':

        @event.listens_for(WorkflowRecord, 'after_insert')
        def fail_write(mapper, connection, target):
            if target.kind == 'document_requirement':
                os._exit(91)
    elif crash:

        @event.listens_for(RuntimeTrace, 'after_insert')
        def fail_trace(mapper, connection, target):
            if target.event == crash:
                os._exit(91)

    lease = claim(factory, uuid.uuid4().hex)
    assert lease is not None
    await execute_lease(factory, lease)
    engine.dispose()


def replay(transport, only=None):
    from sqlalchemy import select
    from app.workflow_models import QueueJob, WorkflowRun, WorkflowRecord
    from app.agent_runtime.models import RunCheckpoint
    from app.agent_runtime.models import RuntimeTrace

    directory = (
        ROOT
        / '.tmp'
        / ((('mcp-' if transport == 'mcp' else '') + 'recovery-replay-') + uuid.uuid4().hex[:8])
    )
    directory.mkdir(parents=True)
    cases = []
    faults = [
        '',
        'source_saved',
        'model_started',
        'model_completed',
        'evidence_validated',
        'before_artifact_commit',
        'artifact_committed',
    ]
    if transport == 'mcp':
        faults += ['mcp_tools_discovered', 'mcp_tool_completed']
    if only:
        faults = [fault for fault in faults if (fault or 'baseline') == only]
        if not faults:
            raise ValueError('Unknown replay case for this transport.')
    for fault in faults:
        label = fault or 'baseline'
        path = directory / (label + '.db')
        seed(path)
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            '--child',
            str(path),
            '--transport',
            transport,
            '--crash',
            fault,
        ]
        first = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=60)
        assert first.returncode == (91 if fault else 0), (label, first.stdout, first.stderr)
        if fault:
            engine, factory = database(path)
            with factory() as session:
                job = session.get(QueueJob, RUN_ID)
                job.lease_until = 0  # Advance the expired-lease boundary without a 30-second sleep.
                session.commit()
            engine.dispose()
            resumed = subprocess.run(
                [*command[:-1], ''], cwd=ROOT, capture_output=True, text=True, timeout=60
            )
            assert resumed.returncode == 0, (label, resumed.stdout, resumed.stderr)
        engine, factory = database(path)
        with factory() as session:
            run = session.get(WorkflowRun, RUN_ID)
            job = session.get(QueueJob, RUN_ID)
            checkpoint = session.get(RunCheckpoint, RUN_ID)
            docs = session.scalars(
                select(WorkflowRecord).where(WorkflowRecord.kind == 'document_requirement')
            ).all()
            sources = session.scalars(
                select(WorkflowRecord).where(WorkflowRecord.kind == 'source')
            ).all()
            program = session.scalars(
                select(WorkflowRecord).where(WorkflowRecord.kind == 'program')
            ).one()
            assert run.status == 'succeeded', (label, run.error, run.result)
            assert job.status == 'done' and checkpoint.state['result']
            assert len(docs) == 4 and len(sources) == 2 and program.data['research_revision'] == 1
            actual = {d.data['type']: d.data['prompt'] for d in docs}
            assert actual == QUOTES, (label, actual)
            source_map = {s.id: s.data['text'] for s in sources}
            assert all(
                any(QUOTES[d.data['type']] in source_map[sid] for sid in d.data['source_ids'])
                for d in docs
            )
            if fault == 'artifact_committed':
                assert (
                    session.scalar(
                        select(RuntimeTrace).where(RuntimeTrace.event == 'artifact_commit_reused')
                    )
                    is not None
                )
            calls = [
                json.loads(line)
                for line in path.with_suffix('.calls.jsonl')
                .read_text(encoding='utf-8')
                .splitlines()
            ]
            assert sum(c['kind'] == 'model' for c in calls) == 3, (label, calls)
            expected_fetches = 3 if fault == 'mcp_tool_completed' else 2
            assert sum(c['kind'] == 'fetch' for c in calls) == expected_fetches, (label, calls)
            if transport == 'mcp':
                assert (
                    session.scalar(
                        select(RuntimeTrace).where(RuntimeTrace.event == 'mcp_tools_discovered')
                    )
                    is not None
                )
                assert not any(
                    c['value']['secret_inherited'] for c in calls if c['kind'] == 'server_boot'
                )
            cases.append(
                {
                    'fault': label,
                    'status': run.status,
                    'deliveries': job.attempts,
                    'model_requests': 3,
                    'fetches': expected_fetches,
                    'materials': len(docs),
                    'sources': len(sources),
                    'program_research_commits': program.data['research_revision'],
                    'reserved_model_calls': checkpoint.state['runtime']['model_calls'],
                }
            )
        engine.dispose()
        print('PASS ' + label, flush=True)
    report = {
        'mode': 'deterministic process-crash replay',
        'network': False,
        'real_model': False,
        'transport': transport,
        'real_mcp_stdio': transport == 'mcp',
        'cases': cases,
        'passed': len(cases),
    }
    (directory / 'report.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print('report=' + str(directory / 'report.json'), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--child', type=Path)
    parser.add_argument('--crash', default='')
    parser.add_argument('--transport', choices=['local', 'mcp'], default='local')
    parser.add_argument('--case')
    args = parser.parse_args()
    os.environ['ICOMPASS_EXECUTION_MODE'] = 'queue'
    os.environ['ICOMPASS_RESEARCH_ENGINE'] = 'harness'
    os.environ['ICOMPASS_RESEARCH_TRANSPORT'] = args.transport
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    os.environ.pop('DEEPSEEK_API_KEY', None)
    asyncio.run(child(args.child, args.crash, args.transport)) if args.child else replay(
        args.transport, args.case
    )
