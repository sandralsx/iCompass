"""Resume import regressions use local text and stubbed models, never real accounts."""

import json
from pathlib import Path
import pytest
from app.resume_import import normalize_resume_field, resume_field_conflict, blank_new_experience
from .test_background_editor import client as client, payload

CASES = json.loads(
    (Path(__file__).parent / 'fixtures/resume_field_equivalence.json').read_text(encoding='utf-8')
)


@pytest.mark.parametrize('sample', CASES)
def test_equivalent_resume_fields(sample):
    assert (
        resume_field_conflict(sample['path'], sample['current'], sample['incoming'])
        is sample['conflict']
    )


def test_normalized_values():
    assert normalize_resume_field('education.gpa.scale', '4.0') == 4
    assert normalize_resume_field('education.courses', 'Java，C++\n数据结构') == [
        'Java',
        'C++',
        '数据结构',
    ]


@pytest.mark.parametrize('invalid', [0, False, []])
def test_invalid_field_types_are_not_treated_as_empty_drafts(invalid):
    assert not blank_new_experience({'kind': 'experience', 'data': {'title': invalid}})


def test_save_ignores_only_wholly_blank_new_experiences(client):
    form = payload(client)
    form['profile']['education']['major'] = 'Updated major'
    form['records'] = [
        {
            'kind': 'experience',
            'data': {
                'title': '  ',
                'description': '\n',
                'type': 'project',
                'confirmed': True,
                'uses': ['advisor', 'writing'],
            },
        },
        {
            'kind': 'experience',
            'data': {'title': 'Real project', 'description': 'Built a prototype'},
        },
    ]
    response = client.post('/api/v1/workflow/background/save', json=form)
    assert response.status_code == 200, response.text
    assert response.json()['background']['education']['major'] == 'Updated major'
    assert [r['data']['title'] for r in response.json()['records']['experience']] == [
        'Real project'
    ]


def test_partial_experience_still_requires_a_title_and_rolls_back(client):
    form = payload(client)
    form['profile']['education']['major'] = 'Must not persist'
    form['records'] = [{'kind': 'experience', 'data': {'title': '', 'description': 'Real content'}}]
    assert client.post('/api/v1/workflow/background/save', json=form).status_code == 422
    assert client.get('/api/v1/workflow/state').json()['background'] == form['base_profile']


def parse_resume(
    client, monkeypatch, model, text='项目经历\nExample project\nBuilt a prototype with a team.'
):
    from app import workflow_runs as runs

    monkeypatch.setenv('DEEPSEEK_API_KEY', 'fixture-not-live')
    monkeypatch.setattr(runs, 'model_json', model)
    file = client.post(
        '/api/v1/workflow/files/paste', json={'text': text, 'purpose': 'resume'}
    ).json()
    result = client.post(
        '/api/v1/workflow/runs', json={'kind': 'parse', 'data': {'file_id': file['id']}}
    )
    assert result.status_code == 200, result.text
    run = client.get('/api/v1/workflow/runs/' + result.json()['id']).json()
    assert run['status'] != 'failed', run
    state = client.get('/api/v1/workflow/state').json()
    extraction = next(
        r for r in state['records']['extraction'] if r['id'] == run['result']['extraction_id']
    )
    return run, extraction['data'], state


def nullable_experience():
    return {
        'title': 'Example project',
        'type': None,
        'organization': None,
        'start': None,
        'end': None,
        'role': None,
        'description': 'Built a prototype with a team.',
        'contribution': None,
        'team_result': None,
        'quote': 'Built a prototype with a team.',
    }


def test_missing_optional_values_do_not_discard_experiences(client, monkeypatch):
    async def model(*args, **kwargs):
        return (
            {'fields': [], 'experiences': [nullable_experience()], 'unknowns': []},
            {},
            'end_turn',
        )

    _, extraction, state = parse_resume(client, monkeypatch, model)
    assert len(extraction['experiences']) == 1
    experience = extraction['experiences'][0]
    assert experience['organization'] == experience['start'] == experience['end'] == ''
    assert experience['description'] == 'Built a prototype with a team.'
    assert experience['source']['verified'] and not experience['confirmed']
    assert not state['records'].get('experience')


def test_omitted_experience_section_gets_one_correction(client, monkeypatch):
    calls = []

    async def model(context, *args, **kwargs):
        calls.append(context)
        experiences = [] if len(calls) == 1 else [nullable_experience()]
        return (
            {'fields': [], 'experiences': experiences, 'unknowns': []},
            {'input_tokens': 10},
            'end_turn',
        )

    run, extraction, _ = parse_resume(client, monkeypatch, model)
    assert len(calls) == 2 and len(extraction['experiences']) == 1
    assert run['usage']['input_tokens'] == 20
    assert calls[0]['pages'] == calls[1]['pages']
    assert 'Unknown optional strings are empty strings' in calls[0]['task']


def test_failed_correction_is_bounded_and_explained(client, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(1)
        return (
            {
                'fields': [],
                'experiences': [{'title': '', 'description': 'Real text'}],
                'unknowns': [],
            },
            {},
            'end_turn',
        )

    _, extraction, _ = parse_resume(client, monkeypatch, model)
    assert len(calls) == 2 and not extraction['experiences']
    assert any('字段格式' in message for message in extraction['unknowns'])
    assert any('经历章节' in message for message in extraction['unknowns'])


def test_resume_without_experience_section_does_not_retry(client, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(1)
        return {'fields': [], 'experiences': [], 'unknowns': []}, {}, 'end_turn'

    parse_resume(
        client, monkeypatch, model, 'Education\nExample University\nNo experience section supplied.'
    )
    assert len(calls) == 1


def test_equal_scores_and_courses_can_merge_without_overwrite(client, monkeypatch):
    form = payload(client)
    form['profile']['education'].update(gpa={'value': 3.73, 'scale': 4}, courses=['Java', 'C++'])
    form['profile']['language'].update(TOEFL=106, TOEFL_status='has_value')
    assert client.post('/api/v1/workflow/background/save', json=form).status_code == 200

    async def model(*args, **kwargs):
        return (
            {
                'fields': [
                    {'path': path, 'value': value, 'quote': 'Score evidence'}
                    for path, value in [
                        ('education.gpa.value', '3.73'),
                        ('education.gpa.scale', '4.0'),
                        ('language.TOEFL', '106'),
                        ('education.courses', 'Java，C++'),
                    ]
                ],
                'experiences': [],
                'unknowns': [],
            },
            {},
            'end_turn',
        )

    run, extraction, _ = parse_resume(
        client, monkeypatch, model, 'Score evidence in a readable resume.'
    )
    assert not any(f['conflict'] for f in extraction['fields'])
    assert extraction['fields'][1]['value'] == 4
    assert extraction['fields'][3]['value'] == ['Java', 'C++']
    response = client.post(
        '/api/v1/workflow/extractions/' + run['result']['extraction_id'] + '/merge',
        json={
            'profile_signature': extraction['profile_signature'],
            'fields': [{'index': i, 'overwrite': False} for i in range(4)],
            'experiences': [],
        },
    )
    assert response.status_code == 200, response.text


def test_repair_provider_error_preserves_first_pass_fields(client, monkeypatch):
    calls = []

    async def model(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise ValueError('Simulated provider outage')
        return (
            {
                'fields': [
                    {
                        'path': 'education.major',
                        'value': 'Computer Science',
                        'quote': 'Example project',
                    }
                ],
                'experiences': [],
                'unknowns': [],
            },
            {},
            'end_turn',
        )

    _, extraction, _ = parse_resume(client, monkeypatch, model)
    assert len(calls) == 2 and len(extraction['fields']) == 1
    assert any('补充识别未完成' in message for message in extraction['unknowns'])
