"""Public catalogue and real discovery flow; all model/web calls are isolated fixtures."""

import copy
import json
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app.main import create_app
from app import workflow_runs as runs
from app.program_catalog import CatalogSearch, CatalogSnapshot, CatalogField
from .session_helpers import prepare


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    app = create_app('sqlite:///' + str(tmp_path / 'catalog-test.db'))
    with TestClient(app) as c:
        prepare(c)
        yield c


def request(c, path, payload):
    response = c.post('/api/v1/workflow/' + path, json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def state(c):
    return c.get('/api/v1/workflow/state').json()


def preference(c, **changes):
    row = state(c)['records']['preferences'][0]
    response = c.patch(
        '/api/v1/workflow/records/' + row['id'],
        json={'revision': row['revision'], 'data': {**row['data'], **changes}},
    )
    assert response.status_code == 200, response.text
    return response.json()


def run(c, kind, data):
    job = request(c, 'runs', {'kind': kind, 'data': data})
    return c.get('/api/v1/workflow/runs/' + job['id']).json()


def test_catalog_browse_is_public_partial_and_does_not_favorite(client):
    before = state(client)
    response = client.get('/api/v1/workflow/catalog/programs')
    assert response.status_code == 200
    result = response.json()
    assert result['coverage']['programs'] == 8 and result['coverage']['universities'] == 5
    assert len(result['programs']) == 8
    assert not state(client)['records'].get('candidate')
    assert len(before['records']['program']) == len(state(client)['records']['program'])
    assert all(
        p['data']['catalog_info']['source_url'].startswith('https://') for p in result['programs']
    )


def test_open_catalog_program_is_idempotent_and_keeps_personal_edits(client):
    catalog = client.get('/api/v1/workflow/catalog/programs').json()
    row = next(p for p in catalog['programs'] if p['id'].startswith('catalog-'))
    first = request(client, 'catalog/programs/' + row['id'] + '/open', {})
    assert request(client, 'catalog/programs/' + row['id'] + '/open', {})['id'] == first['id']
    client.patch(
        '/api/v1/workflow/records/' + first['id'],
        json={
            'revision': first['revision'],
            'data': {'note': 'Personal private note', 'title': 'My edited title'},
        },
    ).json()
    assert (
        request(client, 'catalog/programs/' + row['id'] + '/open', {})['data']['note']
        == 'Personal private note'
    )
    assert (
        client.app.state.catalog.data(row['id'].removeprefix('catalog-'))['title']
        != 'My edited title'
    )
    assert not state(client)['records'].get('candidate')


def test_country_group_and_other_names_are_normalized_and_filter_library(client):
    preference(client, countries=['HK', 'MO', '法国', '日本'])
    assert state(client)['records']['preferences'][0]['data']['countries'] == [
        'HK',
        'MO',
        'FR',
        'JP',
    ]
    assert client.get('/api/v1/workflow/catalog/programs').json()['programs'] == []
    preference(client, countries=['美国'], directions=['软工'])
    result = client.get('/api/v1/workflow/catalog/programs').json()
    assert len(result['programs']) >= 1
    assert all(p['data']['country'] == 'US' for p in result['programs'])


def install_discovery(monkeypatch, calls):
    async def model(context, schema, **kwargs):
        assert kwargs['search'] is True
        calls.append(copy.deepcopy(context))
        return (
            {
                'programs': [
                    {
                        'university': 'Example University',
                        'title': 'Master of Data Science',
                        'degree': 'MS',
                        'country': 'US',
                        'official_url': 'https://example.edu/master-data',
                        'quote': 'Master of Data Science',
                        'reason': 'PRIVATE_MATCH_REASON',
                    }
                ],
                'note': 'Official identity found.',
            },
            {'input_tokens': 1},
            'end_turn',
        )

    async def page(url, allowed_domain=None):
        return {
            'url': url,
            'title': 'Example University',
            'text': 'Example University offers a Master of Data Science. This is the official graduate degree page, describing graduate study and applications.',
            'links': [],
        }

    monkeypatch.setattr(runs, 'model_json', model)
    monkeypatch.setattr(runs, 'fetch_page', page)


def test_guest_can_search_and_cache_is_shared_without_private_match_reasons(client, monkeypatch):
    calls = []
    install_discovery(monkeypatch, calls)
    preference(client, directions=['数据科学'], countries=['US'])
    first = run(client, 'discover', {'n': 12, 'strategy': 'hybrid'})
    assert first['status'] == 'partial' and first['result']['actual_count'] == 1, first
    assert first['result']['online_status'] == 'searched'
    with TestClient(client.app) as other:
        prepare(other)
        preference(other, directions=['数据科学'], countries=['US'])
        second = run(other, 'discover', {'n': 12, 'strategy': 'hybrid'})
        assert second['result']['cache_hit'] is True
        assert 'PRIVATE_MATCH_REASON' not in json.dumps(second)
        assert not state(other)['records'].get('candidate')
    assert len(calls) == 1
    with client.app.state.catalog.factory() as db:
        entry = db.scalar(select(CatalogSearch))
        assert entry
        assert 'PRIVATE_MATCH_REASON' not in json.dumps(entry.program_ids)
        entry.expires_at = '2000-01-01T00:00:00+00:00'
        db.commit()
    assert run(client, 'discover', {'n': 12, 'strategy': 'hybrid'})['result']['cache_hit'] is False
    assert len(calls) == 2


def test_missing_ai_service_still_returns_catalog_with_clear_status(client):
    job = run(client, 'discover', {'n': 12, 'strategy': 'hybrid'})
    assert job['result']['actual_count'] == 8, job
    assert job['result']['online_status'] == 'unavailable'
    assert '尚未配置' in job['result']['note']
    assert not state(client)['records'].get('candidate')


def test_query_and_direction_filters_do_not_reuse_a_different_search(client, monkeypatch):
    calls = []
    install_discovery(monkeypatch, calls)
    preference(client, directions=['data science'])
    run(client, 'discover', {'n': 12, 'strategy': 'hybrid', 'query': 'first'})
    run(client, 'discover', {'n': 12, 'strategy': 'hybrid', 'query': 'second'})
    assert len(calls) == 2


def test_official_requirement_cache_keeps_sources_cycles_and_private_overrides(client, monkeypatch):
    # Model research remains account-only; public search/browse does not.
    prepare(client, account=True)
    catalog = client.get('/api/v1/workflow/catalog/programs').json()
    entry = next(p for p in catalog['programs'] if 'Cornell' in p['data']['university'])
    p = request(client, 'catalog/programs/' + entry['id'] + '/open', {})
    url = p['data']['official_url']
    calls = []

    async def page(url, allowed_domain=None):
        return {
            'url': url,
            'title': 'Official admissions',
            'text': 'Applicants must submit a CV. This is the official admissions page for the graduate computer science degree, with complete application information.',
            'links': [],
        }

    async def model(context, schema, **kwargs):
        calls.append(context)
        return (
            {
                'fields': {
                    'transcripts': {
                        'value': 'Submit a CV',
                        'source_url': url,
                        'quote': 'Applicants must submit a CV.',
                    }
                },
                'requirements': [],
                'document_requirements': [],
                'intakes': [],
                'summary': 'Public official information',
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'fetch_page', page)
    monkeypatch.setattr(runs, 'model_json', model)
    first = run(client, 'research', {'program_id': p['id']})
    assert first['status'] == 'succeeded', first
    row = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    response = client.patch(
        '/api/v1/workflow/records/' + row['id'],
        json={
            'revision': row['revision'],
            'data': {
                'note': 'PRIVATE_STUDENT_NOTE',
                'manual_checks': {'duration': {'value': 'PRIVATE_DURATION', 'status': 'reviewed'}},
            },
        },
    )
    assert response.status_code == 200, response.text
    second = run(client, 'research', {'program_id': p['id']})
    assert second['result']['cache_hit'] is True, second
    assert len(calls) == 1
    with client.app.state.catalog.factory() as db:
        saved = db.scalar(select(CatalogSnapshot))
        assert saved
        assert 'PRIVATE_' not in json.dumps(saved.payload)
        assert db.scalar(select(CatalogField)).source_urls == [url]
        saved.expires_at = '2000-01-01T00:00:00+00:00'
        db.commit()
    third = run(client, 'research', {'program_id': p['id']})
    assert third['status'] == 'succeeded', third
    assert len(calls) == 2
    preference(client, windows=[{'year': 2028, 'term': 'fall', 'month': None}])
    assert run(client, 'research', {'program_id': p['id']})['status'] == 'succeeded'
    assert len(calls) == 3
    updated = next(r for r in state(client)['records']['program'] if r['id'] == p['id'])
    assert updated['data']['manual_checks']['duration']['value'] == 'PRIVATE_DURATION'


def test_periodic_official_page_change_expires_snapshots(client):
    catalog = client.app.state.catalog
    entry = catalog.list({})[0]
    payload = {
        'program': {'fields': {}},
        'sources': [{'url': entry['official_url'], 'text': 'Old official content'}],
        'intakes': [],
        'document_requirements': [],
    }
    catalog.remember_snapshot(entry['official_url'], '2027-fall', payload)
    with catalog.factory() as s:
        row = s.scalar(select(CatalogSnapshot))
        row.expires_at = '2000-01-01T00:00:00+00:00'
        s.commit()

    async def fetch(url, domain):
        return {'url': url, 'text': entry['title'] + ' Updated official content'}

    result = __import__("asyncio").run(catalog.revalidate_due(fetch))
    assert result['checked'] == 1 and result['changed'] == 1
    assert catalog.snapshot(entry['official_url'], '2027-fall') is None


def test_catalog_tables_compile_for_postgresql():
    from sqlalchemy import create_mock_engine
    from app.program_catalog import CatalogBase

    statements = []
    engine = create_mock_engine(
        'postgresql+psycopg://',
        lambda sql, *a, **k: statements.append(str(sql.compile(dialect=engine.dialect))),
    )
    CatalogBase.metadata.create_all(engine)
    assert any('catalog_requirement_snapshots' in sql for sql in statements)
    assert any('catalog_universities' in sql for sql in statements)


def test_discovery_uses_school_index_without_requiring_city(client, monkeypatch):
    # Imported QS/official school identities intentionally have no city column.
    monkeypatch.setattr(
        client.app.state.catalog,
        'institution',
        lambda domain: {'name': 'Example Indexed University', 'country': 'US', 'domain': domain},
    )

    async def model(context, schema, **kwargs):
        return (
            {
                'programs': [
                    {
                        'university': 'Example Indexed University',
                        'title': 'Master of Test Computing',
                        'degree': 'MS',
                        'country': 'US',
                        'city': 'Boston',
                        'official_url': 'https://indexed.edu/masters',
                        'quote': 'Master of Test Computing',
                    }
                ],
                'note': '',
            },
            {},
            'end_turn',
        )

    async def page(url, **kwargs):
        return {
            'url': url,
            'title': 'Master of Test Computing',
            'text': 'Example Indexed University offers the Master of Test Computing. '
            + ('Official graduate programme details. ' * 8),
            'links': [],
        }

    monkeypatch.setattr(runs, 'model_json', model)
    monkeypatch.setattr(runs, 'fetch_page', page)
    job = run(client, 'discover', {'n': 1})
    assert job['status'] == 'succeeded', job
    assert job['result']['actual_count'] == 1
