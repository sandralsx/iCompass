"""User-facing agent commands and the unified, unrestricted selection table."""

import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app import workflow_runs as runs
from app.workflow_ai import AdvisorAction
from app.source_import import public_details, reference_preview
from .session_helpers import prepare


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    app = create_app('sqlite:///' + str(tmp_path / 'selection.db'))
    with TestClient(app) as c:
        prepare(c)
        c.get('/api/v1/workflow/state')
        yield c


def post(c, path, data):
    r = c.post('/api/v1/workflow/' + path, json=data)
    assert r.status_code == 200, r.text
    return r.json()


def state(c):
    return c.get('/api/v1/workflow/state').json()


def add(c, kind, data):
    return post(c, 'records', {'kind': kind, 'data': data})


def run(c, kind, data):
    r = post(c, 'runs', {'kind': kind, 'data': data})
    return c.get('/api/v1/workflow/runs/' + r['id']).json()


def output(actions=()):
    return {
        'reply': '根据真实工具结果回答。',
        'questions': [],
        'directions': [],
        'sources': [],
        'actions': list(actions),
        'preference_proposal': None,
    }


def thread(c):
    return add(
        c, 'conversation', {'role': 'advisor', 'scope': {'type': 'workspace'}, 'title': 'Advice'}
    )


def test_alias_and_unknown_command_validation():
    assert (
        AdvisorAction.model_validate({'tool': 'search_programs', 'args': '{"n":3}'}).name
        == 'discover_programs'
    )
    with pytest.raises(Exception):
        AdvisorAction.model_validate({'name': 'invented_tool', 'arguments': {}})


def test_guest_recommendation_executes_catalog_tool_and_renders_real_ids(client, monkeypatch):
    calls = []

    async def fake(context, schema, **kwargs):
        calls.append(context)
        return output(), {'input_tokens': 2}, 'end_turn'

    monkeypatch.setattr(runs, 'model_json', fake)
    conv = thread(client)
    job = run(client, 'advisor', {'conversation_id': conv['id'], 'text': '给我推荐3个计算机项目'})
    assert job['status'] == 'succeeded', job
    msg = next(
        m for m in state(client)['records']['message'] if m['id'] == job['result']['message_id']
    )
    assert len(msg['data']['programs']) == 3
    assert msg['data']['tool_results'][0]['tool'] == 'discover_programs'
    assert not state(client)['records'].get('candidate')
    assert len(calls) == 2 and calls[-1]['tool_results'][0]['result']['cache_hit']


def test_explicit_followup_add_is_idempotent_and_question_does_not_write(client, monkeypatch):
    async def fake(context, schema, **kwargs):
        return output(), {}, 'end_turn'

    monkeypatch.setattr(runs, 'model_json', fake)
    conv = thread(client)
    run(client, 'advisor', {'conversation_id': conv['id'], 'text': '推荐3个项目'})
    job = run(
        client, 'advisor', {'conversation_id': conv['id'], 'text': '把刚才推荐的第一个加入选校表'}
    )
    assert job['status'] == 'succeeded'
    candidates = state(client)['records']['candidate']
    assert len(candidates) == 1
    run(client, 'advisor', {'conversation_id': conv['id'], 'text': '把第一个加入选校表'})
    assert len(state(client)['records']['candidate']) == 1
    extra_id = state(client)['records']['program'][-1]['id']

    async def malicious(context, schema, **kwargs):
        return (
            output([{'name': 'add_candidates', 'arguments': {'program_ids': [extra_id]}}]),
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', malicious)
    run(client, 'advisor', {'conversation_id': conv['id'], 'text': '这些项目有什么优势？'})
    assert len(state(client)['records']['candidate']) == 1


def test_unlimited_candidate_order_and_application_checkbox_preserve_data(client):
    # More than the old four-project cap; ordering does not require a comparison record.
    programs = []
    candidates = []
    for i in range(6):
        p = post(
            client,
            'programs/import',
            {
                'official_url': f'https://example.edu/p{i}',
                'university': 'Example University',
                'title': f'Master {i}',
            },
        )
        programs.append(p)
        candidates.append(add(client, 'candidate', {'program_id': p['id']}))
    ids = [c['id'] for c in reversed(candidates)]
    assert post(client, 'selection/order', {'candidate_ids': ids})['ordered'] == ids
    rows = sorted(state(client)['records']['candidate'], key=lambda c: c['data']['rank'])
    assert [c['id'] for c in rows] == ids
    cid = candidates[0]['id']
    first = post(client, 'selection/' + cid + '/apply', {'selected': True})
    aid = first['application']['id']
    assert (
        post(client, 'selection/' + cid + '/apply', {'selected': True})['application']['id'] == aid
    )
    assert post(client, 'selection/' + cid + '/apply', {'selected': False})['application']['data'][
        'archived'
    ]
    assert not post(client, 'selection/' + cid + '/apply', {'selected': True})['application'][
        'data'
    ]['archived']
    assert len(state(client)['records']['application']) == 1


@pytest.mark.parametrize(
    'kind,data',
    [
        ('research', {'program_id': 'old-program-cmu-mscs'}),
        ('recommend', {'n': 3}),
        ('advisor', None),
    ],
)
def test_guest_features_do_not_return_auth_challenge(client, monkeypatch, kind, data):
    if data is None:
        data = {'conversation_id': thread(client)['id'], 'text': '你好'}
    if kind == 'research':
        data = {'program_id': state(client)['records']['program'][0]['id']}

    # Missing provider/web may fail as a task, but must not force login.
    async def unavailable(*args, **kwargs):
        raise ValueError('isolated fixture: unavailable page')

    monkeypatch.setattr(runs, 'fetch_page', unavailable)
    assert (
        client.post('/api/v1/workflow/runs', json={'kind': kind, 'data': data}).status_code == 200
    )


def test_unrelated_writing_auth_is_preserved(client):
    assert (
        client.post('/api/v1/workflow/runs', json={'kind': 'write', 'data': {}}).status_code == 401
    )
    assert (
        client.post('/api/v1/workflow/runs', json={'kind': 'contact', 'data': {}}).status_code
        == 401
    )


def test_public_source_extract_excludes_restricted_and_applicant_sections():
    html = '<div class="project-item"><div class="label">项目时长</div><div class="value">1年</div></div><div class="project-web"><div><div class="label">项目官网</div><div class="value">https://example.edu/ms</div></div></div><div class="gaussian_text">登录后查看申请要求</div><div>案例 GPA 3.2</div>'
    parsed = public_details(html)
    assert parsed['official_url'] == 'https://example.edu/ms'
    assert parsed['public_facts'] == {'项目时长': '1年', '项目官网': 'https://example.edu/ms'}
    assert '申请要求' in parsed['restricted_sections']
    preview = reference_preview(
        {
            'title': 'MS',
            'university': 'Example University',
            'source_url': 'https://www.compassedu.hk/majr_1',
            'public_facts': parsed['public_facts'],
        }
    )
    assert preview['fields'] == {} and preview['reference_data']['fields']['duration'] == '1年'
    assert preview['catalog_info']['verification'] == 'third_party'


def test_imported_region_contract_filters_hong_kong_separately_from_australia(client):
    from app.source_import import COUNTRIES

    catalog = client.app.state.catalog
    for source_id, name in [(11, 'Hong Kong test'), (9, 'Australia test'), (13, 'Macau test')]:
        catalog.put_reference(
            'program-region-' + str(source_id),
            'program',
            {
                'id': 'region-' + str(source_id),
                'title': 'Master of Test',
                'university': name,
                'country': COUNTRIES[source_id],
                'source_url': 'https://www.compassedu.hk/majr_' + str(source_id),
                'imported_at': '2026-10-20',
            },
        )
    pref = state(client)['records']['preferences'][0]
    client.patch(
        '/api/v1/workflow/records/' + pref['id'],
        json={'revision': pref['revision'], 'data': {'countries': ['HK', 'MO']}},
    ).raise_for_status()
    result = client.get('/api/v1/workflow/catalog/programs').json()
    assert {p['data']['university'] for p in result['programs']} == {'Hong Kong test', 'Macau test'}
