"""Production evidence gates and bounded repair on synthetic adversarial outputs."""

import importlib.util
import json
from pathlib import Path
import pytest
from app.agents.research_evidence import validate_extraction, persist_bundle
from app.workflow_store import create
from app.workflow_schemas import ProgramData
from .test_recovery_queue import queue_db as queue_db
from .test_agent_workflow import queued_client as queued_client, factory_for, drain, start
from .test_workflow import client as client, program, state, runs
from .fixtures.planning_models import mock_models

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / 'docs/evals/grounding-cases.json').read_text(encoding='utf-8'))
spec = importlib.util.spec_from_file_location(
    'grounding_eval', ROOT / 'scripts/evaluate_agent_outputs.py'
)
evaluator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluator)


@pytest.mark.parametrize('case', DATA['cases'], ids=[c['id'] for c in DATA['cases']])
def test_adversarial_contract_cases(case):
    result = evaluator.evaluate({**DATA, 'cases': [case]})
    assert result['matched'] == 1, result['cases']


@pytest.mark.parametrize('operator', ['AND', 'OR'])
def test_one_invalid_predicate_keeps_entire_requirement_unknown(operator):
    quote = 'A GPA of 3.0 on a 4 point scale and IELTS 7.0 are required.'
    req = {
        'id': 'academic',
        'title': 'Entry conditions',
        'text': quote,
        'category': 'academic',
        'necessity': 'required',
        'operator': operator,
        'source_url': 'https://example.edu/a',
        'quote': quote,
        'criteria': [{'field': 'gpa', 'minimum': 3, 'scale': 4}, {'field': 'IELTS', 'minimum': 8}],
    }
    bundle = validate_extraction(
        {'requirements': [req]}, [{'id': 's', 'url': req['source_url'], 'text': quote}], {}, set()
    )
    assert len(bundle.requirements) == 1
    assert bundle.requirements[0]['criteria'] == []
    assert 'criterion:unsupported_number' in bundle.issues


def test_restored_research_bundle_rechecks_scale_before_commit(queue_db):
    from app.agents.research_evidence import EvidenceBundle

    with queue_db() as s:
        p = create(
            s,
            'program',
            ProgramData(
                university='Synthetic U', title='Master', official_url='https://example.edu/a'
            ).model_dump(mode='json'),
        )
        req = {
            'id': 'gpa',
            'title': 'GPA',
            'category': 'academic',
            'text': 'GPA 3.0 is required.',
            'necessity': 'required',
            'operator': 'AND',
            'criteria': [{'field': 'gpa', 'minimum': 3, 'scale': 4}],
            'source_ids': ['s'],
            'quote': 'GPA 3.0 is required.',
            'reviewed': False,
        }
        bundle = EvidenceBundle(requirements=[req])
        persist_bundle(s, p, p.revision, bundle, [], 'recovery-fixture', complete=False)
        assert p.data['requirements'][0]['criteria'] == []
        assert 'criterion:unsupported_scale' in bundle.issues


def test_selection_repairs_once_and_records_only_error_code(queued_client, monkeypatch):
    c = queued_client
    mock_models(monkeypatch)
    original = runs.model_json
    attempts = []

    async def repair(context, schema, **kwargs):
        output, usage, stop = await original(context, schema, **kwargs)
        if schema.__name__ == 'SelectionOutput':
            attempts.append(context)
            if len(attempts) == 1:
                output['items'][0]['claims'][0]['text'] = 'A total of 99 CVs is required.'
        return output, usage, stop

    monkeypatch.setattr(runs, 'model_json', repair)
    p = program(c, 'repair')
    rid = start(c, [p['id']])
    drain(factory_for(c))
    final = c.get('/api/v1/workflow/runs/' + rid).json()
    assert final['status'] == 'succeeded', final
    assert len(attempts) == 2 and attempts[1]['validation_feedback']['code'] == 'unsupported_number'
    graph = c.get('/api/v1/workflow/runs/' + rid + '/graph').json()
    selection = next(t for t in graph['tasks'] if t['agent'] == 'selection')
    trace = c.get('/api/v1/workflow/runs/' + selection['run_id'] + '/trace').json()['events']
    rejected = [e for e in trace if e['event'] == 'output_rejected']
    assert len(rejected) == 1 and rejected[0]['data']['code'] == 'unsupported_number'
    assert '99 CVs' not in json.dumps(trace)
    assert selection['result']['items'][0]['claims'][0]['source_url'] == p['data']['official_url']


def test_local_response_evaluation_requires_complete_case_ids():
    with pytest.raises(ValueError):
        evaluator.evaluate(DATA, {})
    responses = {c['id']: [] for c in DATA['cases']}
    result = evaluator.evaluate(DATA, responses)
    assert result['status'] == 'failed'
    assert result['outcomes'].get('invalid_schema') == len(DATA['cases'])


def test_optimistic_old_research_outcome_cannot_hide_new_evidence_issue(queued_client, monkeypatch):
    from app.agent_runtime.runner import RuntimeHarness

    c = queued_client
    mock_models(monkeypatch)
    model = runs.model_json
    page = runs.fetch_page
    original_run = RuntimeHarness.run
    quote = 'A GPA of 3.0 is required.'

    async def with_page(url, **kwargs):
        value = await page(url, **kwargs)
        return {**value, 'text': value['text'] + ' ' + quote}

    async def with_rule(context, schema, **kwargs):
        output, usage, stop = await model(context, schema, **kwargs)
        if schema.__name__ == 'ResearchExtractionOutput':
            output['requirements'] = [
                {
                    'id': 'gpa',
                    'title': 'GPA',
                    'category': 'academic',
                    'text': quote,
                    'necessity': 'required',
                    'criteria': [{'field': 'gpa', 'minimum': 3, 'scale': 4}],
                    'source_url': context['pages'][0]['url'],
                    'quote': quote,
                }
            ]
        return output, usage, stop

    async def old_success(self, decide, validate):
        outcome = await original_run(self, decide, validate)
        return outcome.model_copy(update={'status': 'succeeded', 'unresolved': []})

    monkeypatch.setattr(runs, 'model_json', with_rule)
    monkeypatch.setattr(runs, 'fetch_page', with_page)
    monkeypatch.setattr(RuntimeHarness, 'run', old_success)
    p = program(c, 'old-outcome')
    job = c.post(
        '/api/v1/workflow/runs', json={'kind': 'research', 'data': {'program_id': p['id']}}
    ).json()
    drain(factory_for(c))
    result = c.get('/api/v1/workflow/runs/' + job['id']).json()
    assert result['status'] == 'partial' and result['result']['runtime']['status'] == 'partial', (
        result
    )
    assert any(i['error'] == 'criterion:unsupported_scale' for i in result['result']['issues'])
    saved = next(row for row in state(c)['records']['program'] if row['id'] == p['id'])
    assert saved['data']['requirements'][0]['criteria'] == []
