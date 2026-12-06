"""The chat and explicit writing operations share the bounded Writing Agent."""

import pytest
from app import workflow_runs as runs
from app.workflow_ai import WritingOutput
from app.agent_runtime.models import RuntimeTrace
from app.workflow_materials import build_items
from .test_agent_workflow import queued_client as queued_client, factory_for, drain
from .test_workflow import client as client, add, state
from .session_helpers import prepare


def writing_chat(c, doc=None, role='teacher'):
    return add(
        c,
        'conversation',
        {
            'role': role,
            'title': 'Writing',
            'scope': {'type': 'document', 'id': doc['id']} if doc else {'type': 'workspace'},
        },
    )


def model_fixture(monkeypatch, *, used=None):
    calls = []

    async def model(context, schema, **kwargs):
        calls.append(context)
        assert schema is WritingOutput
        return (
            WritingOutput(
                content='My complete proposed essay.',
                feedback='I kept the confirmed facts.',
                used_material_ids=used or [],
            ).model_dump(),
            {},
            'stop',
        )

    monkeypatch.setattr(runs, 'model_json', model)
    return calls


@pytest.mark.parametrize('kind', ['write', 'advisor'])
def test_teacher_chat_uses_writing_agent_and_keeps_full_body_with_feedback(
    queued_client, monkeypatch, kind
):
    c = queued_client
    calls = model_fixture(monkeypatch)
    doc = add(c, 'document', {'title': 'General SOP', 'content': 'Original body'})
    conv = writing_chat(c, doc)
    data = {'conversation_id': conv['id'], 'text': 'Please write a complete general SOP.'}
    if kind == 'write':
        data.update(action='chat', document_id=doc['id'])
    response = c.post(
        '/api/v1/workflow/runs', json={'kind': kind, 'data': data, 'request_id': 'one-writing-turn'}
    )
    assert response.status_code == 200, response.text
    factory = factory_for(c)
    drain(factory)
    job = c.get('/api/v1/workflow/runs/' + response.json()['id']).json()
    assert job['status'] == 'succeeded', job
    assert len(calls) == 1
    assert calls[0]['agent'] == 'writing'
    assert 'actual complete prose' in calls[0]['task']
    messages = state(c)['records']['message']
    reply = next(m for m in messages if m['id'] == job['result']['message_id'])
    assert 'My complete proposed essay.' in reply['data']['content']
    assert 'I kept the confirmed facts.' in reply['data']['content']
    assert reply['data']['version_id'] == job['result']['version_id']
    current = next(d for d in state(c)['records']['document'] if d['id'] == doc['id'])
    assert current['data']['content'] == 'Original body'
    with factory() as session:
        events = session.query(RuntimeTrace).filter(RuntimeTrace.run_id == job['id']).all()
        assert any(e.event == 'runtime_started' and e.data['agent'] == 'writing' for e in events)
        assert any(e.event == 'skill_loaded' and e.data['name'] == 'write-document' for e in events)
    accepted = c.post(
        '/api/v1/workflow/versions/' + job['result']['version_id'] + '/accept',
        json={'revision': current['revision']},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()['data']['content'] == 'My complete proposed essay.'
    duplicate = c.post(
        '/api/v1/workflow/runs', json={'kind': kind, 'data': data, 'request_id': 'one-writing-turn'}
    )
    assert duplicate.json()['id'] == job['id']
    assert len([m for m in state(c)['records']['message'] if m['data']['role'] == 'user']) == 1


def test_writing_chat_without_document_can_discuss_and_generate_prose(queued_client, monkeypatch):
    c = queued_client
    model_fixture(monkeypatch)
    conv = writing_chat(c)
    r = c.post(
        '/api/v1/workflow/runs',
        json={
            'kind': 'write',
            'data': {
                'action': 'chat',
                'conversation_id': conv['id'],
                'text': 'Help me draft an opening.',
            },
        },
    )
    assert r.status_code == 200, r.text
    drain(factory_for(c))
    job = c.get('/api/v1/workflow/runs/' + r.json()['id']).json()
    assert job['status'] == 'succeeded', job
    assert job['result']['version_id'] is None
    assert state(c)['records']['message'][-1]['data']['content'].startswith(
        'My complete proposed essay.'
    )


def test_chat_rejects_wrong_role_or_document_scope(queued_client):
    c = queued_client
    first = add(c, 'document', {'title': 'First'})
    second = add(c, 'document', {'title': 'Second'})
    conv = writing_chat(c, first)
    assert (
        c.post(
            '/api/v1/workflow/runs',
            json={
                'kind': 'write',
                'data': {
                    'action': 'chat',
                    'conversation_id': conv['id'],
                    'document_id': second['id'],
                    'text': 'Draft',
                },
            },
        ).status_code
        == 422
    )
    advisor = writing_chat(c, role='advisor')
    assert (
        c.post(
            '/api/v1/workflow/runs',
            json={
                'kind': 'write',
                'data': {'action': 'chat', 'conversation_id': advisor['id'], 'text': 'Draft'},
            },
        ).status_code
        == 422
    )


def test_writing_runtime_accepts_context_that_fits_the_shared_writing_budget(
    queued_client, monkeypatch
):
    c = queued_client
    calls = model_fixture(monkeypatch)
    doc = add(c, 'document', {'title': 'Long CV', 'type': 'CV', 'content': 'Original ' * 7900})
    r = c.post(
        '/api/v1/workflow/runs',
        json={'kind': 'write', 'data': {'document_id': doc['id'], 'action': 'revise'}},
    )
    assert r.status_code == 200, r.text
    drain(factory_for(c))
    job = c.get('/api/v1/workflow/runs/' + r.json()['id']).json()
    assert job['status'] == 'succeeded', job
    assert len(calls) == 1


def test_unknown_material_metadata_does_not_block_prose(queued_client, monkeypatch):
    c = queued_client
    model_fixture(monkeypatch, used=['not-permitted'])
    doc = add(c, 'document', {'title': 'CV', 'type': 'CV', 'content': 'Original'})
    conv = writing_chat(c, doc)
    r = c.post(
        '/api/v1/workflow/runs',
        json={
            'kind': 'write',
            'data': {
                'document_id': doc['id'],
                'conversation_id': conv['id'],
                'action': 'chat',
                'text': 'Revise',
            },
        },
    )
    drain(factory_for(c))
    job = c.get('/api/v1/workflow/runs/' + r.json()['id']).json()
    assert job['status'] == 'succeeded', job
    version = c.get('/api/v1/workflow/records/' + job['result']['version_id']).json()
    assert version['data']['content'] == 'My complete proposed essay.'
    assert version['data']['material_ids'] == []


def test_degree_certificate_is_not_a_material_checklist_item():
    program = {
        'fields': {'documents': {'value': 'CV; transcripts; degree certificate'}},
        'requirements': [],
    }
    items, _ = build_items(program, [])
    assert 'material:degree_certificate' not in {i['id'] for i in items}
    assert {'material:cv', 'material:transcripts'} <= {i['id'] for i in items}


def test_legacy_teacher_and_write_chat_share_writing_authentication(queued_client):
    c = queued_client
    assert c.post('/api/v1/auth/logout').status_code == 200
    prepare(c)
    state(c)
    teacher = writing_chat(c)
    for kind in ['write', 'advisor']:
        response = c.post(
            '/api/v1/workflow/runs',
            json={
                'kind': kind,
                'data': {
                    'action': 'chat',
                    'conversation_id': teacher['id'],
                    'text': 'Write a draft',
                },
            },
        )
        assert response.status_code == 401, response.text
    advisor = writing_chat(c, role='advisor')
    response = c.post(
        '/api/v1/workflow/runs',
        json={
            'kind': 'advisor',
            'data': {'conversation_id': advisor['id'], 'text': 'Discuss study directions'},
        },
    )
    assert response.status_code == 200, response.text


def test_search_terms_only_use_public_program_metadata(monkeypatch):
    from app import research_chat

    calls = []

    class Response:
        is_error = False

        def json(self):
            return {
                'results': [
                    {
                        'title': 'Requirements',
                        'url': 'https://school.edu/requirements',
                        'content': 'GRE is optional.',
                    }
                ]
            }

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            calls.append(kwargs['json'])
            return Response()

    monkeypatch.setenv('DEEPSEEK_API_KEY', 'fixture-key')
    monkeypatch.setattr(research_chat.httpx, 'AsyncClient', Client)
    import asyncio

    result = asyncio.run(
        research_chat.search_public_web(
            {
                'title': 'CS Masters',
                'university': 'School',
                'official_url': 'https://school.edu/program',
                'profile': 'secret applicant details',
            },
            'tests',
            community=True,
        )
    )
    assert len(calls) == 3
    assert all('secret' not in c['query'] and len(c['query']) <= 128 for c in calls)
    assert 'site:school.edu' in calls[0]['query']
    assert 'GRE' in calls[0]['query']
    assert 'site:zhihu.com' in calls[1]['query']
    assert 'site:xiaohongshu.com' in calls[2]['query']
    assert result['pages'][0]['kind'] == 'official'


def test_research_chat_executes_search_and_keeps_official_and_community_links(
    queued_client, monkeypatch
):
    from app import research_chat
    from app.workflow_ai import AdvisorOutput
    from .test_workflow import program

    c = queued_client
    p = program(c, 'research-chat')
    conv = add(c, 'conversation', {'role': 'advisor', 'scope': {'type': 'program', 'id': p['id']}})
    seen = []

    async def search(public, topic, **kwargs):
        seen.append((public['title'], topic))
        return {
            'pages': [
                {
                    'title': 'Official',
                    'url': 'https://example.edu/requirements',
                    'text': 'GRE optional',
                    'kind': 'official',
                },
                {
                    'title': 'Experience',
                    'url': 'https://www.zhihu.com/question/fixture',
                    'text': 'Individual experience',
                    'kind': 'community',
                },
            ]
        }

    async def model(context, schema, **kwargs):
        if context.get('tool_results'):
            assert context['tool_results'][0]['result']['pages'][1]['kind'] == 'community'
            return AdvisorOutput(reply='官网与个人经验应分别判断。').model_dump(), {}, 'stop'
        return (
            AdvisorOutput(
                reply='查找中',
                actions=[
                    {
                        'name': 'search_web',
                        'arguments': {'program_id': p['id'], 'topic': 'tests', 'community': True},
                    }
                ],
            ).model_dump(),
            {},
            'stop',
        )

    monkeypatch.setattr(research_chat, 'search_public_web', search)
    monkeypatch.setattr(runs, 'model_json', model)
    response = c.post(
        '/api/v1/workflow/runs',
        json={
            'kind': 'advisor',
            'data': {'conversation_id': conv['id'], 'text': '查官网和知乎GRE要求'},
        },
    )
    drain(factory_for(c))
    job = c.get('/api/v1/workflow/runs/' + response.json()['id']).json()
    assert job['status'] == 'succeeded', job
    reply = next(
        m for m in state(c)['records']['message'] if m['id'] == job['result']['message_id']
    )
    assert 'https://example.edu/requirements' in reply['data']['content']
    assert 'https://www.zhihu.com/question/fixture' in reply['data']['content']
    assert [p['kind'] for p in reply['data']['web_sources']] == ['official', 'community']
    assert len(seen) == 1
