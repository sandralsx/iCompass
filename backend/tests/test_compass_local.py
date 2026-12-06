"""Local dataset import and offline consumption through the real application API."""

import json
import sqlite3
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from app.main import create_app
from app.compass_local import import_snapshot
from app.program_catalog import CatalogReference, CatalogReferenceDetail
from .session_helpers import prepare


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / 'source.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript(
            'CREATE TABLE entities(kind,source_id,source_url,index_payload,state,last_capture_id); CREATE TABLE captures(id,payload);'
        )
        for kind, sid in [('university', '92'), ('program', '65696'), ('program', '70000')]:
            url = f'https://www.compassedu.hk/{"majr" if kind == "program" else "univ"}_{sid}'
            index = {
                'university': 'Johns Hopkins University',
                'university_zh': '约翰霍普金斯大学',
                'title': 'Financial Mathematics' if sid == '65696' else 'Local Only Program',
                'title_zh': '金融数学' if sid == '65696' else '本地项目',
                'country': 'US',
                'tags': ['finance'],
                'univ_col_id': 92,
                'imported_at': '2026-10-20T00:00:00Z',
            }
            facts = [{'label': '项目时长', 'value': '3学期'}]
            if sid != '70000':
                facts.append(
                    {
                        'label': '项目官网',
                        'value': 'https://engineering.jhu.edu/financial-mathematics/',
                    }
                )
            capture = {
                'kind': kind,
                'source_id': sid,
                'source_url': url,
                'source_type': 'third_party',
                'access': 'authenticated',
                'captured_at': '2026-10-21T00:00:00Z',
                'issues': ['unresolved_template:gpa_requirements'] if kind == 'program' else [],
                'groups': {
                    'identity': {},
                    'introduction': {
                        'fields': facts,
                        'source_html': '<script>not for rendering</script>',
                    },
                    'curriculum': {
                        'courses': [
                            {'name': 'Course One', 'category': 'core'},
                            {'name': 'Course Two', 'category': 'elective'},
                        ]
                    },
                    'application_cycles': {
                        'intakes': [
                            {
                                'year': 2027,
                                'rounds': [{'date': '2026-12-15'}, {'date': '2027-02-15'}],
                            }
                        ]
                    },
                    'language_requirements': {
                        'exams': [{'test': 'IELTS', 'scores': [{'label': '写作', 'value': '6.5'}]}]
                    },
                },
            }
            db.execute('INSERT INTO captures VALUES(?,?)', ('capture-' + sid, json.dumps(capture)))
            db.execute(
                'INSERT INTO entities VALUES(?,?,?,?,?,?)',
                (
                    kind,
                    sid,
                    url,
                    json.dumps(index),
                    'partial' if kind == 'program' else 'captured_needs_review',
                    'capture-' + sid,
                ),
            )
        db.execute(
            'INSERT INTO entities VALUES(?,?,?,?,?,?)',
            (
                'program',
                '99999',
                'https://www.compassedu.hk/majr_99999',
                json.dumps(
                    {'title': 'Uncaptured Program', 'university': 'Example', 'country': 'GB'}
                ),
                'failed',
                None,
            ),
        )
    return path


def test_import_is_idempotent_and_does_not_promote_or_overwrite_facts(snapshot, tmp_path):
    app = create_app('sqlite:///' + str(tmp_path / 'application.db'))
    catalog = app.state.catalog
    original = snapshot.read_bytes()
    try:
        official_before = len(catalog.list({}))
        first = import_snapshot(catalog, snapshot)
        assert first['counts'] == {
            'program': 3,
            'program_details': 2,
            'university': 1,
            'university_details': 1,
        }
        import_snapshot(catalog, snapshot)
        with catalog.factory() as db:
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(CatalogReference)
                    .where(CatalogReference.kind == 'program')
                )
                == 3
            )
            assert db.scalar(select(func.count()).select_from(CatalogReferenceDetail)) == 3
        assert len(catalog.list({})) == official_before
        assert snapshot.read_bytes() == original
        entry = catalog.reference('program-compass-65696')
        assert entry['country'] == 'US' and entry['capture_state'] == 'partial'
        detail = catalog.reference_detail(entry['detail_id'])
        assert len(detail['groups']['curriculum']['courses']) == 2
        assert len(detail['groups']['application_cycles']['intakes'][0]['rounds']) == 2
        assert 'source_html' not in detail['groups']['introduction']
        assert detail['issues'] == ['unresolved_template:gpa_requirements']
    finally:
        catalog.close()
        app.state.identities.close()
        app.state.engine.dispose()


def test_search_open_and_detail_work_offline_and_preserve_user_edits(
    snapshot, tmp_path, monkeypatch
):
    app = create_app('sqlite:///' + str(tmp_path / 'application.db'))
    import_snapshot(app.state.catalog, snapshot)

    async def no_network(*args, **kwargs):
        raise AssertionError('Local catalog must not fetch the source website')

    monkeypatch.setattr('httpx.AsyncClient.get', no_network)
    with TestClient(app) as client:
        prepare(client)
        results = client.get('/api/v1/workflow/catalog/programs?q=金融数学').json()['programs']
        assert len(results) == 1
        row = results[0]
        assert 'groups' not in row['data']['reference_data']
        opened = client.post('/api/v1/workflow/catalog/programs/' + row['id'] + '/open', json={})
        assert opened.status_code == 200, opened.text
        program = opened.json()
        assert program['data']['fields'] == {}
        assert program['data']['reference_data']['fields']['duration'] == '3学期'
        assert program['data']['catalog_info']['verification'] == 'third_party'
        detail = client.get('/api/v1/workflow/catalog/references/program-compass-65696').json()
        assert (
            detail['detail']['groups']['language_requirements']['exams'][0]['scores'][0]['value']
            == '6.5'
        )
        assert detail['university_detail']['source_id'] == '92'
        changed = client.patch(
            '/api/v1/workflow/records/' + program['id'],
            json={
                'revision': program['revision'],
                'data': {
                    'note': 'My private note',
                    'title': 'My edited title',
                    'manual_checks': {
                        'duration': {'value': 'personal duration', 'status': 'reviewed'}
                    },
                },
            },
        )
        assert changed.status_code == 200, changed.text
        import_snapshot(app.state.catalog, snapshot)
        again = client.post(
            '/api/v1/workflow/catalog/programs/' + row['id'] + '/open', json={}
        ).json()
        assert again['id'] == program['id'] and again['data']['title'] == 'My edited title'
        assert again['data']['note'] == 'My private note'
        assert again['data']['manual_checks']['duration']['value'] == 'personal duration'
        schools = client.get('/api/v1/workflow/catalog/universities?q=约翰').json()['universities']
        assert schools[0]['name'] == 'Johns Hopkins University'
        local = client.post(
            '/api/v1/workflow/catalog/programs/catalog-reference-program-compass-70000/open',
            json={},
        )
        assert local.status_code == 200, local.text
        assert local.json()['data']['domain_status'] == 'needs_review'
        assert (
            client.get('/api/v1/workflow/catalog/references/program-compass-99999').status_code
            == 404
        )
