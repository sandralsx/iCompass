"""A single Save must persist all fields or none of them."""

import copy
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from .session_helpers import prepare


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app('sqlite:///' + str(tmp_path / 'background.db'), seed=False)) as c:
        prepare(c)
        yield c


def payload(c):
    profile = c.get('/api/v1/workflow/state').json()['background']
    return {
        'base_profile': profile,
        'profile': copy.deepcopy(profile),
        'records': [],
        'extraction_ids': [],
    }


def browser_numbers(value):
    """JSON.stringify emits 100 for a JavaScript Number read as 100.0."""
    if isinstance(value, dict):
        return {k: browser_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [browser_numbers(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def test_browser_can_save_imported_experience_after_scores_exist(client):
    data = payload(client)
    data['profile']['education']['gpa'] = {'value': 90.64, 'scale': 100}
    data['profile']['language'].update(IELTS=7, IELTS_status='has_value')
    first = client.post('/api/v1/workflow/background/save', json=browser_numbers(data))
    assert first.status_code == 200, first.text
    data = browser_numbers(payload(client))
    data['records'] = [
        {
            'kind': 'experience',
            'data': {
                'title': 'Imported internship',
                'description': 'Resume facts',
                'confirmed': True,
            },
        }
    ]
    second = client.post('/api/v1/workflow/background/save', json=data)
    assert second.status_code == 200, second.text
    state = client.get('/api/v1/workflow/state').json()
    assert state['records']['experience'][0]['data']['title'] == 'Imported internship'


def test_save_profile_and_edit_experience_without_duplicate(client):
    data = payload(client)
    data['profile']['education']['university'] = 'Example University'
    data['records'] = [
        {
            'kind': 'experience',
            'data': {'title': 'Research project', 'description': 'Original', 'confirmed': True},
        }
    ]
    r = client.post('/api/v1/workflow/background/save', json=data)
    assert r.status_code == 200, r.text
    state = r.json()
    assert state['background']['education']['university'] == 'Example University'
    row = state['records']['experience'][0]
    data = payload(client)
    data['records'] = [{k: row[k] for k in ['id', 'kind', 'revision', 'data']}]
    data['records'][0]['data']['description'] = 'Updated'
    r = client.post('/api/v1/workflow/background/save', json=data)
    assert r.status_code == 200, r.text
    rows = r.json()['records']['experience']
    assert len(rows) == 1 and rows[0]['data']['description'] == 'Updated'


def test_invalid_record_rolls_back_entire_form(client):
    data = payload(client)
    data['profile']['education']['university'] = 'Must not persist'
    data['records'] = [
        {'kind': 'experience', 'data': {'title': 'Valid'}},
        {
            'kind': 'exam',
            'data': {'type': 'IELTS', 'category': 'language', 'total': 10, 'scale': 9},
        },
    ]
    r = client.post('/api/v1/workflow/background/save', json=data)
    assert r.status_code == 422
    state = client.get('/api/v1/workflow/state').json()
    assert state['background'] == data['base_profile']
    assert not state['records'].get('experience')


def test_older_form_cannot_overwrite_newer_profile(client):
    old = payload(client)
    fresh = copy.deepcopy(old)
    fresh['profile']['education']['university'] = 'Latest'
    assert client.post('/api/v1/workflow/background/save', json=fresh).status_code == 200
    old['profile']['education']['university'] = 'Stale'
    assert client.post('/api/v1/workflow/background/save', json=old).status_code == 409
    assert (
        client.get('/api/v1/workflow/state').json()['background']['education']['university']
        == 'Latest'
    )


def test_resume_import_fills_initial_profile_and_preserves_onboarding(client, monkeypatch):
    import base64
    from app import workflow_runs as runs

    monkeypatch.setenv('DEEPSEEK_API_KEY', 'fixture-not-live')

    async def extract(context, schema, **kwargs):
        return (
            {
                'fields': [
                    {
                        'path': 'education.university',
                        'value': 'Example University',
                        'quote': 'Example University',
                    },
                    {
                        'path': 'education.major',
                        'value': 'Software Engineering',
                        'quote': 'Software Engineering',
                    },
                ],
                'experiences': [
                    {
                        'title': 'Research project',
                        'type': 'project',
                        'description': 'Built a prototype',
                        'quote': 'Built a prototype',
                    }
                ],
                'unknowns': [],
            },
            {},
            'end_turn',
        )

    monkeypatch.setattr(runs, 'model_json', extract)
    initial = client.get('/api/v1/workflow/state').json()
    text = b'Example University. Software Engineering. Built a prototype.'
    uploaded = client.post(
        '/api/v1/workflow/files',
        json={
            'filename': 'resume.txt',
            'content_base64': base64.b64encode(text).decode(),
            'purpose': 'resume',
        },
    )
    assert uploaded.status_code == 200, uploaded.text
    run = client.post(
        '/api/v1/workflow/runs', json={'kind': 'parse', 'data': {'file_id': uploaded.json()['id']}}
    )
    assert run.status_code == 200, run.text
    finished = client.get('/api/v1/workflow/runs/' + run.json()['id']).json()
    assert finished['status'] == 'succeeded', finished
    state = client.get('/api/v1/workflow/state').json()
    extraction = next(
        row
        for row in state['records']['extraction']
        if row['id'] == finished['result']['extraction_id']
    )
    assert state['background'] == initial['background']
    updated = copy.deepcopy(initial['background'])
    updated['education'].update(university='Example University', major='Software Engineering')
    response = client.post(
        '/api/v1/workflow/background/save',
        json=browser_numbers(
            {
                'base_profile': initial['background'],
                'profile': updated,
                'records': [
                    {
                        'kind': 'experience',
                        'data': {**extraction['data']['experiences'][0], 'confirmed': True},
                    }
                ],
                'extraction_ids': [extraction['id']],
            }
        ),
    )
    assert response.status_code == 200, response.text
    reloaded = client.get('/api/v1/workflow/state').json()
    assert reloaded['background']['education']['university'] == 'Example University'
    assert reloaded['background']['education']['major'] == 'Software Engineering'
    assert reloaded['background']['language']['IELTS_status'] is None
    assert reloaded['records']['experience'][0]['data']['confirmed'] is True
    assert reloaded['records']['extraction'][0]['data']['merged'] is True
    assert reloaded['background_status'] == initial['background_status']


def test_remove_experience_is_saved_atomically_and_retains_history(client):
    data = payload(client)
    data['records'] = [{'kind': 'experience', 'data': {'title': 'Delete me'}}]
    saved = client.post('/api/v1/workflow/background/save', json=data).json()
    entry = saved['records']['experience'][0]
    removal = payload(client)
    removal['removed_experiences'] = [{'id': entry['id'], 'revision': entry['revision'] + 1}]
    assert client.post('/api/v1/workflow/background/save', json=removal).status_code == 409
    assert client.get('/api/v1/workflow/state').json()['records']['experience']
    removal['removed_experiences'][0]['revision'] = entry['revision']
    result = client.post('/api/v1/workflow/background/save', json=removal)
    assert result.status_code == 200, result.text
    assert not result.json()['records'].get('experience')
    assert client.get('/api/v1/workflow/records/' + entry['id']).json()['data']['archived']
    assert client.get('/api/v1/workflow/records/' + entry['id'] + '/history').json()
