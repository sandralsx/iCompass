"""Offline contract evaluation using the same validators as production.

--responses accepts local JSON keyed by case ID, for separately captured outputs.
No network/model provider is imported or called by this entry point.
"""

import argparse
import json
from pathlib import Path
import sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))


def evaluate(dataset, responses=None):
    from app.agents.grounding import validate_claims
    from app.agents.research_evidence import criterion_evidence_issue
    from app.agent_runtime.errors import ContractViolation
    from pydantic import ValidationError
    from app.workflow_schemas import Criterion

    cases = dataset['cases']
    ids = [c['id'] for c in cases]
    if not cases or len(ids) != len(set(ids)):
        raise ValueError('Evaluation case IDs must be unique and nonempty.')
    if responses is not None and set(responses) != set(ids):
        raise ValueError('Responses must cover every case ID exactly once.')
    rows = []
    for case in cases:
        if case['kind'] == 'claim':
            item = (
                responses[case['id']]
                if responses is not None
                else {
                    'source_ids': case.get('source_ids', ['source-a']),
                    'claims': case.get(
                        'claims',
                        [
                            {
                                'text': case.get('text', ''),
                                'quote': case.get('quote', ''),
                                'source_id': case.get('source_id', 'source-a'),
                            }
                        ],
                    ),
                }
            )
            try:
                if not isinstance(item, dict):
                    raise TypeError('Invalid response shape.')
                validate_claims(item, dataset['program'], dataset['pages'])
                actual = 'accepted'
            except ContractViolation as error:
                actual = error.code
            except (ValidationError, TypeError, KeyError):
                actual = 'invalid_schema'
        elif case['kind'] == 'criterion':
            payload = responses[case['id']] if responses is not None else case
            try:
                criterion = Criterion.model_validate(payload['criterion']).model_dump()
                actual = criterion_evidence_issue(criterion, payload['quote']) or 'accepted'
            except (TypeError, ValueError, KeyError):
                actual = 'invalid_schema'
        else:
            raise ValueError('Unknown evaluation case kind.')
        rows.append(
            {
                'id': case['id'],
                'kind': case['kind'],
                'expected': case['expected'],
                'actual': actual,
                'passed': actual == case['expected'],
            }
        )
    matched = sum(r['passed'] for r in rows)
    negatives = [r for r in rows if r['expected'] != 'accepted']
    positives = [r for r in rows if r['expected'] == 'accepted']
    return {
        'suite': 'grounding-contracts-v1',
        'dataset_version': dataset['version'],
        'status': 'passed' if matched == len(rows) else 'failed',
        'total': len(rows),
        'matched': matched,
        'rejection_cases': {
            'total': len(negatives),
            'rejected': sum(r['actual'] != 'accepted' for r in negatives),
        },
        'valid_cases': {
            'total': len(positives),
            'accepted': sum(r['actual'] == 'accepted' for r in positives),
        },
        'outcomes': dict(Counter(r['actual'] for r in rows)),
        'cases': rows,
        'model_api_calls': 0,
        'synthetic_data': True,
        'separately_captured_responses': responses is not None,
        'not_measured': [
            'semantic entailment or negation correctness',
            'real model answer accuracy',
            'admission outcomes',
        ],
    }


def main(args):
    data = json.loads(args.dataset.read_text(encoding='utf-8-sig'))
    responses = (
        json.loads(args.responses.read_text(encoding='utf-8-sig')) if args.responses else None
    )
    result = evaluate(data, responses)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(
        json.dumps(
            {
                k: result[k]
                for k in ('status', 'total', 'matched', 'rejection_cases', 'valid_cases')
            },
            ensure_ascii=False,
        )
    )
    raise SystemExit(0 if result['status'] == 'passed' else 1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--dataset', type=Path, default=ROOT / 'docs/evals/grounding-cases.json')
    parser.add_argument('--responses', type=Path)
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/phase7-grounding-eval.json')
    main(parser.parse_args())
