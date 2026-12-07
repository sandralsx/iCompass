"""Identity boundaries and actual guest-to-account persistence."""

import time
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.advising import StandardProfile
from .session_helpers import prepare


@pytest.fixture
def app(tmp_path):
    return create_app(f"sqlite:///{tmp_path / 'identity-test.db'}")


def test_readiness_does_not_create_a_guest_workspace(app):
    with TestClient(app) as client:
        for _ in range(3):
            response = client.get('/healthz')
            assert response.status_code == 200
            assert response.json() == {'status': 'ok'}
            assert 'set-cookie' not in response.headers
        with app.state.identities.connect() as db:
            assert db.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0] == 0


def patch(client, university, step=1):
    profile = StandardProfile().model_dump()
    profile['education']['university'] = university
    response = client.patch(
        '/api/v1/advising/state',
        json={'standard_profile': profile, 'profile_step': step, 'profile_started': True},
    )
    assert response.status_code == 200, response.text


def credentials(email='alice@example.test'):
    return {'email': email, 'password': 'TestPassword123'}


def register(client, email='alice@example.test'):
    response = client.post('/api/v1/auth/register', json=credentials(email))
    assert response.status_code == 200, response.text
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response.json()


def login(client, **extra):
    response = client.post('/api/v1/auth/login', json={**credentials(), **extra})
    if response.status_code == 200:
        client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response


def read(client):
    return client.get('/api/v1/advising/state').json()


def test_visitors_are_isolated_and_cannot_read_each_others_objects(app):
    with TestClient(app) as a, TestClient(app) as b:
        prepare(a)
        prepare(b)
        patch(a, 'Alice University', 3)
        assert read(b)['standard_profile']['education']['university'] == ''
        application = a.post(
            '/api/v1/applications', json={'program_id': 'cmu-mscs-fall-2027'}
        ).json()
        task = a.post(
            '/api/v1/applications/' + application['id'] + '/tasks', json={'title': 'Private task'}
        ).json()
        assert b.get('/api/v1/applications').json() == []
        assert b.patch('/api/v1/tasks/' + task['id'], json={'completed': True}).status_code == 404
        assert (
            b.post(
                '/api/v1/applications/' + application['id'] + '/tasks', json={'title': 'attack'}
            ).status_code
            == 404
        )
        assert read(a)['profile_step'] == 3


def test_register_keeps_draft_rotates_session_and_password_is_hashed(app):
    with TestClient(app) as client:
        guest = prepare(client)
        old = dict(client.cookies)
        patch(client, 'Guest University', 2)
        who = register(client)
        assert who['authenticated'] and who['workspace_id'] == guest['workspace_id']
        assert read(client)['standard_profile']['education']['university'] == 'Guest University'
        client.get('/api/v1/auth/session').headers
        with app.state.identities.connect() as db:
            encoded = db.execute('SELECT password FROM users').fetchone()[0]
            assert encoded != 'TestPassword123' and ':' in encoded
    with TestClient(app) as stolen:
        stolen.cookies.update(old)
        assert not prepare(stolen)['authenticated']
        assert read(stolen)['standard_profile']['education']['university'] == ''


def test_login_from_second_browser_and_logout_revocation(app):
    with TestClient(app) as a, TestClient(app) as b:
        prepare(a)
        patch(a, 'Account University')
        register(a)
        prepare(b)
        bad = b.post('/api/v1/auth/login', json={**credentials(), 'password': 'WrongPassword123'})
        assert bad.status_code == 401
        assert login(b).status_code == 200
        assert read(b)['standard_profile']['education']['university'] == 'Account University'
        old = dict(b.cookies)
        response = b.post('/api/v1/auth/logout', json={})
        assert response.status_code == 200 and not response.json()['authenticated']
        b.headers['X-CSRF-Token'] = response.json()['csrf_token']
        assert read(b)['standard_profile']['education']['university'] == ''
    with TestClient(app) as stale:
        stale.cookies.update(old)
        assert not prepare(stale)['authenticated']


def test_existing_account_and_guest_draft_require_explicit_choice_and_both_survive(app):
    with TestClient(app) as a, TestClient(app) as b:
        prepare(a)
        patch(a, 'Original Account')
        account = register(a)
        prepare(b)
        patch(b, 'New Guest')
        conflict = login(b)
        assert conflict.status_code == 409 and conflict.json()['detail'] == 'DRAFT_CHOICE_REQUIRED'
        assert read(b)['standard_profile']['education']['university'] == 'New Guest'
        assert login(b, draft_choice='guest').status_code == 200
        assert read(b)['standard_profile']['education']['university'] == 'New Guest'
        assert read(a)['standard_profile']['education']['university'] == 'Original Account'
        drafts = b.get('/api/v1/auth/workspaces').json()
        assert len(drafts) == 2
        assert (
            b.post(
                '/api/v1/auth/workspaces/' + account['workspace_id'] + '/use', json={}
            ).status_code
            == 200
        )
        assert read(b)['standard_profile']['education']['university'] == 'Original Account'
        assert len(b.get('/api/v1/auth/workspaces').json()) == 2


def test_csrf_origin_and_server_side_ai_gates(app):
    with TestClient(app) as client:
        prepare(client)
        assert (
            client.post(
                '/api/v1/advising/jobs', json={'kind': 'discover', 'school': 'MIT'}
            ).status_code
            == 401
        )
        assert client.post('/api/v1/advising/confirm/cmu-mscs-fall-2027').status_code == 401
        assert (
            client.patch(
                '/api/v1/advising/state',
                json={'profile_step': 2},
                headers={'X-CSRF-Token': 'wrong'},
            ).status_code
            == 403
        )
        assert (
            client.post(
                '/api/v1/auth/register',
                json=credentials(),
                headers={'Origin': 'https://evil.example'},
            ).status_code
            == 403
        )
        response = client.post('/api/v1/auth/register', json=credentials())
        assert response.status_code == 200
        assert (
            'HttpOnly' in response.headers['set-cookie']
            and 'SameSite=lax' in response.headers['set-cookie']
        )
        assert (
            client.post(
                '/api/v1/auth/logout', json={}, headers={'X-CSRF-Token': 'wrong'}
            ).status_code
            == 403
        )


def test_guest_cookie_and_step_survive_restart(tmp_path):
    url = f"sqlite:///{tmp_path / 'restart.db'}"
    with TestClient(create_app(url)) as first:
        prepare(first)
        patch(first, 'Persistent Guest', 4)
        cookies = dict(first.cookies)
    with TestClient(create_app(url)) as second:
        second.cookies.update(cookies)
        prepare(second)
        assert read(second)['profile_step'] == 4
        assert read(second)['standard_profile']['education']['university'] == 'Persistent Guest'


def test_cannot_switch_to_another_accounts_workspace(app):
    with TestClient(app) as a, TestClient(app) as b:
        prepare(a)
        one = register(a)
        prepare(b)
        register(b, 'bob@example.test')
        assert (
            b.post('/api/v1/auth/workspaces/' + one['workspace_id'] + '/use', json={}).status_code
            == 404
        )


def test_auth_rate_limit_and_expired_identity(app):
    with TestClient(app) as client:
        prepare(client)
        for _ in range(12):
            assert login(client).status_code == 401
        assert login(client).status_code == 429
        with app.state.identities.connect() as db:
            db.execute('UPDATE sessions SET expires=?', (time.time() - 1,))
        assert client.patch('/api/v1/advising/state', json={'profile_step': 1}).status_code == 401
        assert not prepare(client)['authenticated']


def test_local_legacy_transfer_is_one_time_and_not_shared(tmp_path):
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    app = create_app(url)
    from app.database import Base
    from app.advising import AdvisingState, Intention

    Base.metadata.create_all(app.state.engine)
    from sqlalchemy.orm import Session

    value = StandardProfile().model_dump()
    value['education']['university'] = 'Preserved Legacy'
    with Session(app.state.engine) as session:
        session.add(
            AdvisingState(
                id=1,
                data={
                    'standard_profile': value,
                    'profile_status': 'not_started',
                    'intention': Intention().model_dump(),
                    'shortlist_ids': [],
                },
            )
        )
        session.commit()
    code = app.state.identities.prepare_legacy()
    with TestClient(app) as owner, TestClient(app) as stranger:
        prepare(owner)
        prepare(stranger)
        assert read(stranger)['standard_profile']['education']['university'] == ''
        restored = owner.post('/api/v1/auth/restore-local', json={'code': code})
        assert restored.status_code == 200
        owner.headers['X-CSRF-Token'] = restored.json()['csrf_token']
        assert read(owner)['standard_profile']['education']['university'] == 'Preserved Legacy'
        assert stranger.post('/api/v1/auth/restore-local', json={'code': code}).status_code == 404
