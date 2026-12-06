"""Real Chromium against an offline school fixture; never contacts a real school or AI."""

import socket
import pytest
from fastapi.testclient import TestClient
from app import portal_api
from app.portal_browser import PortalBrowsers, public_target
from .test_workflow import client as client, state, program, app_for, set_profile, add, patch
from .session_helpers import prepare

HTML = '''<!doctype html><title>School application</title><form onsubmit="event.preventDefault();document.title='Submitted'">
<label>Undergraduate university<input name="university"></label>
<label>Major<input name="major" value="Previous major"></label>
<label>Password<input type="password" value="secret-password"></label>
<label>Passport number<input name="passport" value="secret-id"></label>
<input type="hidden" name="csrf" value="secret-token"><button>Submit application</button>
<label>Upload transcript<input type="file" name="transcript"></label>
<button type="button" onclick="alert('School message')">Show message</button></form>'''


@pytest.fixture
def school(client, monkeypatch):
    original_start = PortalBrowsers.start

    def start(manager):
        original_start(manager)
        if getattr(manager, '_test_ready', False):
            return
        manager._test_ready = True
        original_context = manager.browser.new_context

        def context(**kwargs):
            ctx = original_context(**kwargs)
            ctx.route(
                'https://school.example/**',
                lambda route: route.fulfill(status=200, content_type='text/html', body=HTML),
            )
            return ctx

        manager.browser.new_context = context

    monkeypatch.setattr(PortalBrowsers, 'start', start)
    state(client)
    application = app_for(client, program(client, 'portal'))
    set_profile(
        client, {'education': {'university': 'Confirmed University', 'major': 'Computer Science'}}
    )
    response = client.post(
        '/api/v1/portal/sessions',
        json={'application_id': application['id'], 'url': 'https://school.example/apply'},
    )
    assert response.status_code == 200, response.text
    sid = response.json()['id']
    return client, client.app.state.portal_browsers, sid, application


def inspect(manager, owner, sid):
    return manager.executor.submit(manager.inspect, owner, sid).result(timeout=15)


def test_real_browser_preview_fill_and_no_submit(school, monkeypatch):
    c, manager, sid, app = school
    seen = {}

    async def model(context, schema, **kwargs):
        seen.update(context)
        fields = {f['label']: f for f in context['page']['fields']}
        assert not any('secret-' in str(f) for f in fields.values())
        return (
            {
                'reply': '请核对学校和专业。',
                'questions': [],
                'mappings': [
                    {
                        'field_id': fields['Undergraduate university']['id'],
                        'source_id': 'education.university',
                        'option': None,
                    },
                    {
                        'field_id': fields['Major']['id'],
                        'source_id': 'education.major',
                        'option': None,
                    },
                    {'field_id': '0:999', 'source_id': 'invented.name', 'option': None},
                ],
            },
            {},
            'stop',
        )

    monkeypatch.setattr(portal_api, 'model_json', model)
    response = c.post(f'/api/v1/portal/sessions/{sid}/analyze', json={})
    assert response.status_code == 200, response.text
    plan = response.json()
    assert len(plan['proposals']) == 2
    assert plan['proposals'][0]['value'] == 'Confirmed University'
    assert plan['proposals'][1]['existing'] == 'Previous major'
    # Analysis only proposes, and cannot silently fill or submit.
    owner = prepare(c)['workspace_id']
    before = inspect(manager, owner, sid)
    assert before['title'] == 'School application'
    assert before['fields'][0]['value'] == ''
    applied = c.post(
        f'/api/v1/portal/sessions/{sid}/apply',
        json={'plan_id': plan['plan_id'], 'field_ids': [p['field_id'] for p in plan['proposals']]},
    )
    assert applied.status_code == 200, applied.text
    assert len(applied.json()['filled']) == 2
    after = inspect(manager, owner, sid)
    assert [f['value'] for f in after['fields']] == ['Confirmed University', 'Computer Science']
    assert after['title'] == 'School application'
    assert (
        c.post(
            f'/api/v1/portal/sessions/{sid}/apply',
            json={'plan_id': plan['plan_id'], 'field_ids': ['0:0']},
        ).status_code
        == 409
    )


def test_other_workspace_cannot_read_or_control_browser(school):
    c, manager, sid, app = school
    with TestClient(c.app) as other:
        prepare(other)
        assert other.get(f'/api/v1/portal/sessions/{sid}').status_code == 409
        assert (
            other.post(
                f'/api/v1/portal/sessions/{sid}/actions', json={'kind': 'text', 'text': 'foreign'}
            ).status_code
            == 409
        )
        assert (
            other.post(
                '/api/v1/portal/sessions',
                json={'application_id': app['id'], 'url': 'https://school.example/apply'},
            ).status_code
            == 404
        )
    assert c.get(f'/api/v1/portal/sessions/{sid}').status_code == 200


def test_stale_page_and_changed_profile_reject_fill(school, monkeypatch):
    c, manager, sid, app = school

    async def model(context, schema, **kwargs):
        return (
            {
                'reply': '匹配院校',
                'questions': [],
                'mappings': [
                    {'field_id': '0:0', 'source_id': 'education.university', 'option': None}
                ],
            },
            {},
            'stop',
        )

    monkeypatch.setattr(portal_api, 'model_json', model)
    plan = c.post(f'/api/v1/portal/sessions/{sid}/analyze', json={}).json()
    set_profile(c, {'education': {'university': 'Updated University'}})
    result = c.post(
        f'/api/v1/portal/sessions/{sid}/apply',
        json={'plan_id': plan['plan_id'], 'field_ids': ['0:0']},
    )
    assert result.status_code == 409
    plan = c.post(f'/api/v1/portal/sessions/{sid}/analyze', json={}).json()
    assert (
        c.post(
            f'/api/v1/portal/sessions/{sid}/actions', json={'kind': 'key', 'key': 'Tab'}
        ).status_code
        == 200
    )
    assert (
        c.post(
            f'/api/v1/portal/sessions/{sid}/apply',
            json={'plan_id': plan['plan_id'], 'field_ids': ['0:0']},
        ).status_code
        == 409
    )


def test_public_proxy_rejects_private_dns_and_special_ports(monkeypatch):
    monkeypatch.setattr(
        socket,
        'getaddrinfo',
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))],
    )
    with pytest.raises(ValueError):
        public_target('school.example', 443)
    for host, port in [('127.0.0.1', 443), ('school.example', 9333), ('localhost', 80)]:
        with pytest.raises(ValueError):
            public_target(host, port)


def test_invalid_url_does_not_launch_browser(client):
    state(client)
    application = app_for(client, program(client, 'invalid'))
    for url in ['file:///etc/passwd', 'http://127.0.0.1', 'https://school.example:9333']:
        assert (
            client.post(
                '/api/v1/portal/sessions', json={'application_id': application['id'], 'url': url}
            ).status_code
            == 422
        )
    assert client.app.state.portal_browsers.browser is None


def test_selected_review_document_is_available_without_truncation(school, monkeypatch):
    c, manager, sid, application = school
    content = 'Confirmed document ' + 'x' * 31000
    doc = add(
        c,
        'document',
        {
            'title': 'Selected SOP',
            'application_id': application['id'],
            'content': content,
            'stale': True,
            'stale_reason': 'Background changed',
        },
    )
    assert (
        patch(c, application, {'tracking': {'selected_document_ids': [doc['id']]}}).status_code
        == 200
    )

    async def model(context, schema, **kwargs):
        assert context['confirmed_sources']['document.' + doc['id']]['value'] == content
        assert context['confirmed_sources']['document.' + doc['id']]['needs_review'] is True
        assert (
            context['confirmed_sources']['document.' + doc['id']]['review_reason']
            == 'Background changed'
        )
        return {'reply': '已读取选定版本。', 'questions': [], 'mappings': []}, {}, 'stop'

    monkeypatch.setattr(portal_api, 'model_json', model)
    assert c.post(f'/api/v1/portal/sessions/{sid}/analyze', json={}).status_code == 200


def test_school_dialog_and_explicit_file_upload(school):
    import base64
    import time
    from concurrent.futures import ThreadPoolExecutor

    c, manager, sid, application = school
    owner = prepare(c)['workspace_id']

    def click(label, role=False):
        entry = manager.owned(owner, sid)
        locator = (
            entry['page'].get_by_role('button', name=label)
            if role
            else entry['page'].get_by_label(label)
        )
        box = locator.bounding_box()
        return {
            'kind': 'click',
            'x': box['x'] + box['width'] / 2,
            'y': box['y'] + box['height'] / 2,
        }

    coordinates = manager.executor.submit(click, 'Show message', True).result(timeout=10)
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(c.post, f'/api/v1/portal/sessions/{sid}/actions', json=coordinates)
        deadline = time.monotonic() + 10
        while not manager.sessions[sid].get('dialog_state') and time.monotonic() < deadline:
            time.sleep(0.05)
        assert manager.sessions[sid].get('dialog_state'), 'School dialog did not open'
        frame = c.get(f'/api/v1/portal/sessions/{sid}').json()
        assert frame['dialog']['message'] == 'School message'
        assert (
            c.post(
                f'/api/v1/portal/sessions/{sid}/actions', json={'kind': 'dialog', 'accept': True}
            ).status_code
            == 200
        )
        assert pending.result(timeout=10).status_code == 200
    coordinates = manager.executor.submit(click, 'Upload transcript').result(timeout=10)
    assert c.post(f'/api/v1/portal/sessions/{sid}/actions', json=coordinates).status_code == 200
    assert c.get(f'/api/v1/portal/sessions/{sid}').json()['file_chooser'] is True
    file = c.post(
        '/api/v1/workflow/files',
        json={
            'filename': 'transcript.txt',
            'content_base64': base64.b64encode(b'Offline test file').decode(),
            'purpose': 'evidence',
        },
    ).json()
    assert (
        c.post(f'/api/v1/portal/sessions/{sid}/upload', json={'file_id': file['id']}).status_code
        == 200
    )

    def selected_file():
        return (
            manager.owned(owner, sid)['page']
            .get_by_label('Upload transcript')
            .evaluate('(e)=>e.files[0].name')
        )

    assert manager.executor.submit(selected_file).result(timeout=10) == 'transcript.txt'
