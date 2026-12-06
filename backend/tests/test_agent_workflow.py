"""Offline collaboration contracts, one-worker liveness and scoped proposals."""

import asyncio
import pytest
from app import workflow_runs as runs
from app.workflow_models import WorkflowRun, WorkflowRecord, QueueJob
from app.queue_worker import execute_lease
from app.task_queue import claim, LeaseLost, fenced_factory
from .test_workflow import client as client, state, program, add, patch, set_profile
from .fixtures.planning_models import mock_models


def start(c, ids):
    response = c.post(
        '/api/v1/workflow/runs',
        json={
            'kind': 'coordinate',
            'data': {'program_ids': ids},
            'request_id': 'coordinate-fixture',
        },
    )
    assert response.status_code == 200, response.text
    return response.json()['id']


def drain(factory, limit=20):
    count = 0
    for _ in range(limit):
        lease = claim(factory, 'fixture-worker')
        if not lease:
            break
        asyncio.run(execute_lease(factory, lease))
        count += 1
    assert count < limit, 'Task graph did not quiesce with one worker'
    return count


@pytest.fixture
def queued_client(client, monkeypatch):
    monkeypatch.setenv('ICOMPASS_EXECUTION_MODE', 'queue')
    monkeypatch.setenv('ICOMPASS_RESEARCH_ENGINE', 'harness')
    state(client)
    yield client


def factory_for(c):
    workspace = c.get('/api/v1/auth/session').json()['workspace_id']
    return c.app.state.identities.workspace_factory(workspace)


def test_one_worker_completes_real_research_comparison_material_chain(queued_client, monkeypatch):
    c = queued_client
    contexts = mock_models(monkeypatch)
    ps = [program(c, 'graph-a'), program(c, 'graph-b')]
    # These private materials must never enter Selection or Application contexts.
    add(
        c,
        'material',
        {'title': 'Do not disclose private story', 'confirmed': True, 'uses': ['writing']},
    )
    rid = start(c, [p['id'] for p in ps])
    factory = factory_for(c)
    lease = claim(factory, 'one-worker')
    assert lease.run_id == rid
    asyncio.run(execute_lease(factory, lease))
    with factory() as s:
        assert s.get(WorkflowRun, rid).status == 'waiting'
        assert s.get(QueueJob, rid).status == 'waiting' and s.get(QueueJob, rid).lease_token is None
    # Current data is read when the specialist actually runs, not at parent enqueue.
    set_profile(c, {'language': {'IELTS': 7.5, 'IELTS_status': 'has_value'}})
    assert drain(factory) == 5  # two research, comparison, materials, parent aggregation
    final = c.get('/api/v1/workflow/runs/' + rid).json()
    assert final['status'] == 'succeeded', final
    assert final['usage']['input_tokens'] == 32
    graph = c.get('/api/v1/workflow/runs/' + rid + '/graph').json()
    assert len(graph['tasks']) == 4 and all(t['status'] == 'succeeded' for t in graph['tasks'])
    saved = state(c)['records']
    assert len(saved['document_requirement']) == 8
    assert len(saved['application_brief']) == 1 and len(saved['recommendation']) == 1
    assert not saved.get('application') and not saved.get('task')
    selection = next(ctx for name, ctx in contexts if name == 'SelectionOutput')
    assert selection['profile']['language']['IELTS'] == 7.5
    assert 'permitted_materials' not in selection
    assert 'Do not disclose private story' not in str(contexts)
    application = next(ctx for name, ctx in contexts if name == 'ApplicationOutput')
    assert 'profile' not in application and application['comparison_artifact_id']
    for t in graph['tasks']:
        assert c.post('/api/v1/workflow/runs/' + t['run_id'] + '/retry').status_code == 409
    # New request id cannot bypass an active coordination scope.
    assert (
        c.post('/api/v1/workflow/runs', json={'kind': 'selection', 'data': {}}).status_code == 422
    )


def test_stop_revokes_child_lease_and_retry_keeps_successful_research(queued_client, monkeypatch):
    c = queued_client
    contexts = mock_models(monkeypatch)
    ps = [program(c, 'stop-a'), program(c, 'stop-b')]
    rid = start(c, [p['id'] for p in ps])
    factory = factory_for(c)
    for _ in range(2):
        lease = claim(factory, 'old')
        asyncio.run(execute_lease(factory, lease))
    inflight = claim(factory, 'old')
    assert c.post('/api/v1/workflow/runs/' + rid + '/stop').status_code == 200
    assert claim(factory, 'new') is None
    with pytest.raises(LeaseLost):
        with fenced_factory(factory, inflight)() as s:
            s.get(WorkflowRun, inflight.run_id).status = 'succeeded'
            s.commit()
    assert c.post('/api/v1/workflow/runs/' + rid + '/retry').status_code == 200
    drain(factory)
    final = c.get('/api/v1/workflow/runs/' + rid).json()
    assert final['status'] == 'succeeded', final
    assert sum(name == 'ResearchExtractionOutput' for name, _ in contexts) == 2
    assert len(state(c)['records']['document_requirement']) == 8


def test_cross_project_citation_rejected_and_downstream_report_stays_scoped(
    queued_client, monkeypatch
):
    c = queued_client
    mock_models(monkeypatch, bad_source=True)
    p = program(c, 'bad-citation')
    rid = start(c, [p['id']])
    factory = factory_for(c)
    drain(factory)
    final = c.get('/api/v1/workflow/runs/' + rid).json()
    assert final['status'] == 'partial'
    graph = c.get('/api/v1/workflow/runs/' + rid + '/graph').json()
    assert next(t for t in graph['tasks'] if t['agent'] == 'selection')['status'] == 'failed'
    assert not state(c)['records'].get('recommendation')
    # Research success is retained while the failed proposal is regenerated.
    contexts = mock_models(monkeypatch)
    assert c.post('/api/v1/workflow/runs/' + rid + '/retry').status_code == 200
    drain(factory)
    assert c.get('/api/v1/workflow/runs/' + rid).json()['status'] == 'succeeded'
    assert all(name != 'ResearchExtractionOutput' for name, _ in contexts)
    assert len(state(c)['records']['application_brief']) == 1


def test_writing_receipt_and_input_changes_guard_current_document(queued_client, monkeypatch):
    c = queued_client
    contexts = mock_models(monkeypatch)
    doc = add(c, 'document', {'title': 'Synthetic CV', 'type': 'CV', 'content': 'Original content'})
    job = c.post(
        '/api/v1/workflow/runs',
        json={'kind': 'write', 'data': {'document_id': doc['id'], 'action': 'revise'}},
    ).json()
    factory = factory_for(c)
    drain(factory)
    assert (
        next(r for r in state(c)['records']['document'] if r['id'] == doc['id'])['data']['content']
        == 'Original content'
    )
    patch(c, doc, {'content': 'Latest manual content'})
    with factory() as s:
        r = s.get(WorkflowRun, job['id'])
        assert r.status == 'succeeded', r.error
        result = r.result
        # Simulate lost acknowledgement after the atomic artifact/receipt commit.
        r.status = 'queued'
        s.get(QueueJob, r.id).status = 'ready'
        s.commit()
    drain(factory)
    assert sum(name == 'WritingOutput' for name, _ in contexts) == 1
    assert (
        len([v for v in state(c)['records']['document_version'] if v['data']['action'] == 'revise'])
        == 1
    )
    assert c.get('/api/v1/workflow/runs/' + job['id']).json()['status'] == 'succeeded'
    assert (
        next(r for r in state(c)['records']['document'] if r['id'] == doc['id'])['data']['content']
        == 'Latest manual content'
    )
    assert (
        c.post(
            '/api/v1/workflow/versions/' + result['version_id'] + '/accept', json={'revision': 2}
        ).status_code
        == 409
    )


def test_graph_scope_validation_and_auth_isolation(queued_client, monkeypatch):
    c = queued_client
    p = program(c, 'scope')
    for ids in ([], [p['id'], p['id']], [p['id']] * 7):
        response = c.post(
            '/api/v1/workflow/runs', json={'kind': 'coordinate', 'data': {'program_ids': ids}}
        )
        assert response.status_code == 422
    rid = start(c, [p['id']])
    assert (
        c.post(
            '/api/v1/workflow/runs', json={'kind': 'coordinate', 'data': {'program_ids': [p['id']]}}
        ).status_code
        == 409
    )
    c.post('/api/v1/auth/logout')
    assert c.get('/api/v1/workflow/runs/' + rid + '/graph').status_code == 404


def test_writing_ignores_unknown_metadata_and_reports_limits(queued_client, monkeypatch):
    c = queued_client
    mock_models(monkeypatch)
    req = add(
        c,
        'document_requirement',
        {
            'title': 'Real prompt',
            'type': 'SOP',
            'prompt': 'Explain your goal.',
            'limit': 2,
            'unit': 'words',
        },
    )
    doc = add(
        c,
        'document',
        {'title': 'Scoped SOP', 'requirement_id': req['id'], 'content': 'Original content'},
    )
    factory = factory_for(c)

    async def wrong(context, schema, **kwargs):
        return (
            {'content': 'An unsupported story.', 'used_material_ids': ['private-material']},
            {},
            'stop',
        )

    monkeypatch.setattr(runs, 'model_json', wrong)
    bad = c.post(
        '/api/v1/workflow/runs',
        json={'kind': 'write', 'data': {'document_id': doc['id'], 'action': 'revise'}},
    ).json()
    drain(factory)
    assert c.get('/api/v1/workflow/runs/' + bad['id']).json()['status'] == 'succeeded'
    version = state(c)['records']['document_version'][0]
    assert version['data']['material_ids'] == []
    version = state(c)['records']['document_version'][0]
    assert version['data']['quality_report']['metrics']['over_limit'] is True
    # Even when the body has not changed, updated facts invalidate old proposals.
    set_profile(c, {'language': {'IELTS': 7.0, 'IELTS_status': 'has_value'}})
    assert (
        c.post(
            '/api/v1/workflow/versions/' + version['id'] + '/accept',
            json={'revision': doc['revision']},
        ).status_code
        == 409
    )


def test_inputs_changed_during_generation_roll_back_the_proposal(queued_client, monkeypatch):
    c = queued_client
    mock_models(monkeypatch)
    doc = add(c, 'document', {'title': 'Current CV', 'type': 'CV', 'content': 'Original content'})
    factory = factory_for(c)

    async def changing(context, schema, **kwargs):
        from app.workflow_store import change

        with factory() as s:
            row = s.get(WorkflowRecord, doc['id'])
            change(s, row, {**row.data, 'content': 'Updated while model was running'})
            s.commit()
        return {'content': 'Stale proposal', 'used_material_ids': []}, {}, 'stop'

    monkeypatch.setattr(runs, 'model_json', changing)
    job = c.post(
        '/api/v1/workflow/runs',
        json={'kind': 'write', 'data': {'document_id': doc['id'], 'action': 'revise'}},
    ).json()
    drain(factory)
    assert c.get('/api/v1/workflow/runs/' + job['id']).json()['status'] == 'failed'
    saved = state(c)['records']
    assert not saved.get('document_version')
    assert (
        next(d for d in saved['document'] if d['id'] == doc['id'])['data']['content']
        == 'Updated while model was running'
    )
