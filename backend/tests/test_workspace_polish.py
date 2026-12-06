"""Workspace continuation, explicit exploration and six-character password contract."""

import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from .session_helpers import prepare
from app.identity import Credentials
from pydantic import ValidationError


@pytest.fixture
def application(tmp_path):
    return create_app('sqlite:///' + str(tmp_path / 'workspace-polish.sqlite'), seed=False)


@pytest.mark.parametrize('password', ['abc123', '中文密码六位', '😀😀😀😀😀😀'])
def test_password_minimum_counts_characters_consistently(password):
    assert Credentials(email='test@example.test', password=password).password == password


def test_three_emoji_are_not_a_six_character_password():
    with pytest.raises(ValidationError):
        Credentials(email='test@example.test', password='😀😀😀')


def state(client):
    return client.get('/api/v1/workflow/state').json()


def journey(client):
    return state(client)['records']['journey'][0]['data']


def test_six_character_password_registers_and_logs_in(application):
    credentials = {'email': 'six@example.test', 'password': 'abc123'}
    with TestClient(application) as client:
        prepare(client)
        for endpoint in ['register', 'login']:
            response = client.post(
                '/api/v1/auth/' + endpoint, json={**credentials, 'password': '12345'}
            )
            assert response.status_code == 422
        response = client.post('/api/v1/auth/register', json=credentials)
        assert response.status_code == 200, response.text
        client.headers['X-CSRF-Token'] = response.json()['csrf_token']
        response = client.post('/api/v1/auth/logout', json={})
        client.headers['X-CSRF-Token'] = response.json()['csrf_token']
        response = client.post('/api/v1/auth/login', json=credentials)
        assert response.status_code == 200 and response.json()['authenticated']


def test_overview_does_not_invent_or_overwrite_recent_work(application):
    with TestClient(application) as client:
        prepare(client)
        assert client.post('/api/v1/workflow/visit', json={'path': '/overview'}).status_code == 200
        assert not journey(client).get('last_activity_path')
        doc = client.post(
            '/api/v1/workflow/records',
            json={'kind': 'document', 'data': {'title': 'SOP draft', 'type': 'SOP'}},
        ).json()
        assert (
            client.post(
                '/api/v1/workflow/visit', json={'path': '/writing', 'document_id': doc['id']}
            ).status_code
            == 200
        )
        before = journey(client)
        assert client.post('/api/v1/workflow/visit', json={'path': '/overview'}).status_code == 200
        after = journey(client)
        assert after['last_activity_path'] == '/writing'
        assert after['last_document_id'] == doc['id']
        assert after['last_activity_at'] == before['last_activity_at']


def test_new_accounts_have_private_empty_exploration_state(application):
    with TestClient(application) as a, TestClient(application) as b:
        prepare(a)
        doc = a.post(
            '/api/v1/workflow/records',
            json={'kind': 'document', 'data': {'title': 'Private document', 'type': 'SOP'}},
        ).json()
        program = a.post(
            '/api/v1/workflow/records',
            json={
                'kind': 'program',
                'data': {
                    'university': 'Private School A',
                    'title': 'Private MSc A',
                    'official_url': 'https://private.example.edu/msc',
                },
            },
        )
        assert program.status_code == 200, program.text
        assert (
            a.post(
                '/api/v1/workflow/visit',
                json={
                    'path': '/programs',
                    'explore_mode': 'catalog',
                    'explore_query': 'engineering',
                },
            ).status_code
            == 200
        )
        assert journey(a)['explore_mode'] == 'catalog'
        prepare(b)
        registered = b.post(
            '/api/v1/auth/register', json={'email': 'new@example.test', 'password': 'new123'}
        )
        assert registered.status_code == 200, registered.text
        b.headers['X-CSRF-Token'] = registered.json()['csrf_token']
        fresh = state(b)
        assert not fresh['records'].get('program') and not fresh['records'].get('candidate')
        assert not fresh['records'].get('document') and not fresh['runs']
        assert not journey(b).get('explore_mode')
        assert (
            b.post(
                '/api/v1/workflow/visit', json={'path': '/writing', 'document_id': doc['id']}
            ).status_code
            == 404
        )
        catalog = b.get('/api/v1/workflow/catalog/programs').json()
        assert all(p['data']['title'] != 'Private MSc A' for p in catalog['programs'])


def test_navigation_rejects_invalid_locations_without_changing_history(application):
    with TestClient(application) as client:
        prepare(client)
        before = journey(client)
        for payload in [
            {'path': 'https://external.example/'},
            {'path': '/programs', 'explore_query': 'x' * 301},
            {'path': '/programs', 'document_id': 'not-a-document'},
        ]:
            assert client.post('/api/v1/workflow/visit', json=payload).status_code == 422
        assert journey(client) == before
