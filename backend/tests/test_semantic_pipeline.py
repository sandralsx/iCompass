"""Binding fixes across mock research, persistence and actual consumer APIs."""

import pytest
from types import SimpleNamespace
from app import workflow_runs as runs
from app.agents.evidence_bindings import criterion_binding_issue, VERSION
from app.agents.grounding import validate_claims
from app.agent_runtime.errors import ContractViolation
from app.workflow_materials import build_items
from app.workflow_store import dump
from .test_agent_workflow import queued_client as queued_client, factory_for, drain
from .test_workflow import client as client, program, state, add, app_for, set_profile
from .fixtures.planning_models import mock_models


@pytest.mark.parametrize('kind', ['gap', 'recommendation'])
@pytest.mark.parametrize('current', [True, False])
def test_old_artifacts_require_refresh_without_rewriting_history(kind, current):
    original = {'scope': 'coordinator', 'items': [], 'stale': False}
    if current:
        original['evidence_checker_version'] = VERSION
    row = SimpleNamespace(
        id='a', kind=kind, revision=1, data=original, created_at='fixture', updated_at='fixture'
    )
    view = dump(row)
    assert view['data']['stale'] is not current
    assert row.data['stale'] is False and row.revision == 1


@pytest.mark.parametrize('field,score,scale', [('IELTS', 7, None), ('TOEFL', 100, 120)])
def test_correct_or_branches_keep_their_own_threshold(field, score, scale):
    quote = 'IELTS 7 or TOEFL 100 on a 120 point scale is required.'
    criterion = {'field': field, 'minimum': score, 'scale': scale}
    assert criterion_binding_issue(criterion, quote) is None


def test_correct_component_bindings_are_retained():
    assert (
        criterion_binding_issue(
            {'field': 'IELTS', 'minimum': 7, 'components': {'writing': 6, 'reading': 7}},
            'IELTS 7 overall, writing 6 and reading 7.',
        )
        is None
    )


def test_another_exam_number_cannot_support_a_claim():
    quote = 'IELTS 7 or TOEFL 100 is required.'
    with pytest.raises(ContractViolation):
        validate_claims(
            {
                'source_ids': ['s'],
                'claims': [{'text': 'TOEFL 7 is required.', 'quote': quote, 'source_id': 's'}],
            },
            {'research': {'source_ids': ['s']}},
            {'s': {'url': 'https://example.edu/a', 'text': quote}},
        )


def test_background_discussion_is_not_misclassified_as_unquoted_policy():
    quote = 'IELTS 7 is required.'
    result = validate_claims(
        {
            'reason': 'Your GPA needs an individual review; check the IELTS requirement.',
            'source_ids': ['s'],
            'claims': [{'text': quote, 'quote': quote, 'source_id': 's'}],
        },
        {'research': {'source_ids': ['s']}},
        {'s': {'url': 'https://example.edu/a', 'text': quote}},
    )
    assert len(result) == 1


@pytest.mark.parametrize(
    'text',
    [
        'A CV is required. GRE is not required.',
        'A CV is required; GRE is not required.',
        'A CV is required, but GRE is not required.',
        'A CV is required and GRE is not required.',
        '必须提交简历。GRE不需要提交。',
        '必须提交简历；无需GRE。',
    ],
)
def test_other_exam_negation_never_erases_cv(text):
    items, _ = build_items(
        {'requirements': [{'id': 'cv', 'title': 'CV', 'text': text, 'necessity': 'required'}]}, []
    )
    assert any(item['id'] == 'material:cv' for item in items), items


def test_research_bad_binding_is_downgraded_before_saved_plan(queued_client, monkeypatch):
    c = queued_client
    mock_models(monkeypatch)
    original_model, original_page = runs.model_json, runs.fetch_page
    quote = 'IELTS 7 is required. The application fee is 120 dollars.'

    async def page(url, **kwargs):
        result = await original_page(url, **kwargs)
        return {**result, 'text': result['text'] + ' ' + quote}

    async def model(context, schema, **kwargs):
        result, usage, stop = await original_model(context, schema, **kwargs)
        if schema.__name__ == 'ResearchExtractionOutput':
            result['requirements'] = [
                {
                    'id': 'english',
                    'title': 'English',
                    'category': 'language',
                    'text': quote,
                    'necessity': 'required',
                    'criteria': [{'field': 'TOEFL', 'minimum': 7, 'scale': 120}],
                    'source_url': context['pages'][0]['url'],
                    'quote': quote,
                }
            ]
        return result, usage, stop

    monkeypatch.setattr(runs, 'model_json', model)
    monkeypatch.setattr(runs, 'fetch_page', page)
    p = program(c, 'binding-pipeline')
    created = c.post(
        '/api/v1/workflow/runs', json={'kind': 'research', 'data': {'program_id': p['id']}}
    )
    assert created.status_code == 200, created.text
    rid = created.json()['id']
    drain(factory_for(c))
    job = c.get('/api/v1/workflow/runs/' + rid).json()
    assert job['status'] == 'partial', job
    assert any(issue['error'] == 'criterion:subject_mismatch' for issue in job['result']['issues'])
    saved = next(row for row in state(c)['records']['program'] if row['id'] == p['id'])
    rule = saved['data']['requirements'][0]
    assert rule['reviewed'] is False and rule['criteria'] == []
    trace = c.get('/api/v1/workflow/runs/' + rid + '/trace').json()['events']
    assert any(
        event['event'] == 'evidence_validated' and event['data'].get('checker_version') == VERSION
        for event in trace
    )
    application = app_for(c, saved)
    add(
        c,
        'exam',
        {
            'type': 'TOEFL',
            'category': 'language',
            'status': 'has_value',
            'total': 100,
            'scale': 120,
        },
    )
    set_profile(c, {'language': {'IELTS_status': 'has_value', 'IELTS': 6}})
    planned = c.post('/api/v1/workflow/plans', json={'application_ids': [application['id']]})
    assert planned.status_code == 200, planned.text
    gap = next(
        row
        for row in state(c)['records']['gap']
        if row['data']['application_id'] == application['id']
    )
    assert gap['data']['items'][0]['status'] == 'information_needed'
