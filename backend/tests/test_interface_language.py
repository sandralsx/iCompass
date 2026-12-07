import asyncio

from fastapi.testclient import TestClient

from app.interface_language import current_language, model_system, normalize_language
from app.main import create_app
from app.workflow_models import WorkflowRun
from app.workflow_runs import execute_run
from .session_helpers import prepare


def test_chinese_default_preserves_model_instructions():
    assert normalize_language(None) == 'zh-CN'
    assert normalize_language('unsupported') == 'zh-CN'
    assert normalize_language('en') == 'en'
    assert model_system('original instructions') == 'original instructions'
    token = current_language.set('en')
    try:
        result = model_system('original instructions')
        assert result.startswith('original instructions')
        assert 'Use English' in result
        assert 'source quotations' in result
        assert 'explicit request' in result
    finally:
        current_language.reset(token)


def test_queue_keeps_request_language_and_separates_cached_results(tmp_path, monkeypatch):
    monkeypatch.setenv('ICOMPASS_EXECUTION_MODE', 'queue')
    app = create_app(f'sqlite:///{tmp_path / "language.sqlite"}')
    observed = []

    async def advisor(_session, _data):
        observed.append(current_language.get())
        return {'reply': 'A test reply.'}, {}, 'complete'

    monkeypatch.setitem(
        __import__('app.workflow_runs', fromlist=['OPERATIONS']).OPERATIONS, 'advisor', advisor
    )
    with TestClient(app) as client:
        identity = prepare(client)
        record = client.post(
            '/api/v1/workflow/records',
            json={
                'kind': 'conversation',
                'data': {'role': 'advisor', 'scope': {'type': 'workspace'}},
            },
        )
        assert record.status_code == 200
        data = {'conversation_id': record.json()['id'], 'text': '请帮我规划。'}
        response = client.post(
            '/api/v1/workflow/runs',
            headers={'X-iCompass-Language': 'en'},
            json={'kind': 'advisor', 'data': data},
        )
        assert response.status_code == 200
        run_id = response.json()['id']
        factory = app.state.identities.workspace_factory(identity['workspace_id'])
        with factory() as session:
            assert session.get(WorkflowRun, run_id).payload['interface_language'] == 'en'
        asyncio.run(execute_run(run_id, factory))
        assert observed == ['en']
        assert current_language.get() == 'zh-CN'
        response = client.post(
            '/api/v1/workflow/runs',
            headers={'X-iCompass-Language': 'zh-CN'},
            json={'kind': 'advisor', 'data': data},
        )
        assert response.status_code == 200
        assert response.json()['id'] != run_id


def test_coordinator_children_keep_parent_language(tmp_path):
    from app.agents.coordinator import child
    from app.database import Base, make_database

    engine, factory = make_database(f'sqlite:///{tmp_path / "children.sqlite"}')
    Base.metadata.create_all(engine)
    try:
        with factory() as session:
            parent = WorkflowRun(
                kind='coordinate',
                fingerprint='parent',
                payload={'interface_language': 'en', 'data': {}},
                status='running',
            )
            session.add(parent)
            session.flush()
            result = child(session, parent, 'research-1', 'research', {}, [])
            assert session.get(WorkflowRun, result).payload['interface_language'] == 'en'
    finally:
        engine.dispose()


def test_legacy_research_uses_english_only_when_selected(monkeypatch):
    import httpx
    from pydantic import BaseModel
    from app.advising import web_research

    captured = []

    class Output(BaseModel):
        reply: str

    class Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def post(self, _url, json, **_kwargs):
            captured.append(json)
            return httpx.Response(
                200, json={'content': [{'type': 'text', 'text': '{"reply":"test"}'}]}
            )

    monkeypatch.setenv('DEEPSEEK_API_KEY', 'synthetic-test-key')
    monkeypatch.setattr('app.advising.httpx.AsyncClient', Client)
    for language in ('zh-CN', 'en'):
        token = current_language.set(language)
        try:
            asyncio.run(web_research('synthetic prompt', Output))
        finally:
            current_language.reset(token)
    assert 'system' not in captured[0]
    assert 'Use English' in captured[1]['system']
