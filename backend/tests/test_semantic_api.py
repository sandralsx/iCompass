"""API regressions using fresh fixture databases and synthetic extraction output."""

import pytest

from .test_workflow import (
    client as client,
    program,
    source,
    patch,
    app_for,
    set_profile,
    add,
    state,
)
from app.agents.contracts import ResearchExtractionOutput
from app.agents.research_evidence import validate_extraction


@pytest.mark.parametrize('wrong_field', [True, False], ids=['corrupted_field', 'valid_control'])
def test_api_plan_rejects_unsupported_exam_binding(client, wrong_field):
    p = program(client, 'semantic-binding')
    quote = 'IELTS 7 is required. The application fee is 120 dollars.'
    src = source(client, p, quote)
    criteria = (
        [{'field': 'TOEFL', 'minimum': 7, 'scale': 120}]
        if wrong_field
        else [{'field': 'IELTS', 'minimum': 7}]
    )
    raw = ResearchExtractionOutput.model_validate(
        {
            'requirements': [
                {
                    'id': 'english',
                    'title': 'English',
                    'category': 'language',
                    'text': quote,
                    'necessity': 'required',
                    'criteria': criteria,
                    'source_url': p['data']['official_url'],
                    'quote': quote,
                }
            ]
        }
    ).model_dump()
    bundle = validate_extraction(
        raw, [{'id': src['id'], 'url': p['data']['official_url'], 'text': quote}], p['data'], set()
    )
    if not wrong_field:
        # Positive comparison requires explicit confirmation under the new gate.
        bundle.requirements[0]['reviewed'] = True
    latest = next(row for row in state(client)['records']['program'] if row['id'] == p['id'])
    saved = patch(client, latest, {'requirements': bundle.requirements})
    assert saved.status_code == 200, saved.text
    application = app_for(client, saved.json())
    add(
        client,
        'exam',
        {
            'type': 'TOEFL',
            'category': 'language',
            'status': 'has_value',
            'total': 100,
            'scale': 120,
        },
    )
    set_profile(client, {'language': {'IELTS': 6, 'IELTS_status': 'has_value'}})
    response = client.post('/api/v1/workflow/plans', json={'application_ids': [application['id']]})
    assert response.status_code == 200, response.text
    gap = next(
        row
        for row in state(client)['records']['gap']
        if row['data']['application_id'] == application['id']
    )
    english = next(row for row in gap['data']['items'] if row['requirement_id'] == 'english')
    if wrong_field:
        assert english['status'] == 'information_needed', english
    else:
        assert english['status'] == 'missing', english


@pytest.mark.parametrize('mixed', [True, False], ids=['mixed_negation', 'valid_control'])
def test_api_materials_preserve_required_cv(client, mixed):
    p = program(client, 'semantic-materials')
    quote = 'A CV is required for the graduate application.' + (
        ' GRE is not required.' if mixed else ''
    )
    src = source(client, p, quote)
    latest = next(row for row in state(client)['records']['program'] if row['id'] == p['id'])
    saved = patch(
        client,
        latest,
        {
            'requirements': [
                {
                    'id': 'cv',
                    'title': 'CV',
                    'category': 'materials',
                    'text': quote,
                    'necessity': 'required',
                    'source_ids': [src['id']],
                    'quote': quote,
                }
            ]
        },
    )
    assert saved.status_code == 200, saved.text
    application = app_for(client, saved.json())
    response = client.get('/api/v1/workflow/applications/' + application['id'] + '/materials')
    assert response.status_code == 200, response.text
    assert any(item['id'] == 'material:cv' for item in response.json()['items']), response.json()
