"""Regression cases for semantic bindings and conservative business consumption.

Originally discovered through the explicit audit suite. Production schemas and
functions are exercised without a model, network or personal database.
"""

import copy
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from app.agents.contracts import ResearchExtractionOutput
from app.agents.grounding import validate_claims
from app.agents.research_evidence import criterion_evidence_issue, validate_extraction
from app.agent_runtime.errors import ContractViolation
from app.agents.planning import SelectionOutput
from app.workflow_materials import build_items
from app.workflow_plan import assess, criterion_check
from app.workflow_schemas import Criterion

URL = 'https://example.edu/a'


@pytest.mark.parametrize(
    'quote,text,reject',
    [
        ('A current CV is required.', 'A current CV is not required.', True),
        ('IELTS 7.0 is required.', 'GPA 7.0 is required.', True),
        ('IELTS 7.0 is required.', 'IELTS 7.0 is waived for everyone.', True),
        ('At least 2 references are required.', 'At most 2 references are allowed.', True),
        ('IELTS 7.0 is required.', 'IELTS 7.0 is required.', False),
        ('IELTS 7.0 is required.', 'IELTS 8.0 is required.', True),
    ],
    ids=['negation', 'wrong_subject', 'waiver', 'min_max', 'valid', 'wrong_number'],
)
def test_claim_binding(quote, text, reject):
    item = {'source_ids': ['s'], 'claims': [{'source_id': 's', 'quote': quote, 'text': text}]}
    try:
        validate_claims(
            item,
            {'city': '', 'research': {'source_ids': ['s']}},
            {'s': {'url': URL, 'text': quote}},
        )
        rejected = False
    except (ContractViolation, ValidationError):
        rejected = True
    assert rejected == reject, f'quote={quote!r}; text={text!r}; rejected={rejected}'


@pytest.mark.parametrize(
    'quote,criterion,reject',
    [
        ('IELTS 7.0 is required.', {'field': 'TOEFL', 'minimum': 7}, True),
        ('IELTS 7.0 is required.', {'field': 'IELT', 'minimum': 7}, True),
        ('IELTS at least 7.0 is required.', {'field': 'IELTS', 'maximum': 7}, True),
        (
            'IELTS 7 overall, writing 6 and reading 7.',
            {'field': 'IELTS', 'minimum': 7, 'components': {'writing': 7, 'reading': 6}},
            True,
        ),
        (
            'IELTS 7 is valid for 2 years; GRE 320 is valid for 5 years.',
            {'field': 'IELTS', 'minimum': 7, 'valid_months': 60},
            True,
        ),
        (
            'TOEFL 100 is required. Home Edition is not accepted.',
            {'field': 'TOEFL', 'minimum': 100, 'version': 'Home Edition'},
            True,
        ),
        (
            'Calculus is required. Linear Algebra is not an accepted substitute.',
            {'field': 'courses', 'accepted': ['Linear Algebra']},
            True,
        ),
        ('IELTS 7 is required.', {'field': 'IELTS', 'minimum': 7}, False),
        ('IELTS 7 is required.', {'field': 'IELTS', 'minimum': 8}, True),
    ],
    ids=[
        'exam',
        'unknown_field',
        'min_max',
        'subscores',
        'validity_owner',
        'negated_version',
        'negated_course',
        'valid',
        'wrong_number',
    ],
)
def test_criterion_binding(quote, criterion, reject):
    checked = Criterion.model_validate(criterion).model_dump()
    issue = criterion_evidence_issue(checked, quote)
    assert bool(issue) == reject, f'quote={quote!r}; criterion={criterion}; issue={issue}'


def extraction(quote, **payload):
    raw = {'source_url': URL, 'quote': quote}
    kind = payload.pop('kind')
    value = {kind: [{**raw, **payload}]}
    checked = ResearchExtractionOutput.model_validate(value).model_dump()
    return validate_extraction(checked, [{'id': 's', 'url': URL, 'text': quote}], {}, {2027})


@pytest.mark.parametrize(
    'quote,payload,reject',
    [
        (
            'Submit an SOP of at most 2 pages.',
            {
                'kind': 'document_requirements',
                'title': 'SOP',
                'type': 'SOP',
                'prompt': 'Submit an SOP.',
                'limit': 2,
                'unit': 'words',
            },
            True,
        ),
        (
            'Submit an SOP of at most 2 pages.',
            {
                'kind': 'document_requirements',
                'title': 'CV',
                'type': 'CV',
                'prompt': 'Submit a CV.',
                'limit': 2,
                'unit': 'pages',
            },
            True,
        ),
        (
            'Submit an SOP by 2027-01-15.',
            {
                'kind': 'document_requirements',
                'title': 'SOP',
                'type': 'SOP',
                'prompt': 'Submit an SOP.',
                'deadline': '2027-12-15',
            },
            True,
        ),
        (
            'Submit an SOP of at most 2 pages.',
            {
                'kind': 'document_requirements',
                'title': 'SOP',
                'type': 'SOP',
                'prompt': 'Submit an SOP.',
                'limit': 2,
                'unit': 'pages',
            },
            False,
        ),
        (
            'Applications are accepted for fall 2027 only.',
            {'kind': 'intakes', 'year': 2027, 'term': 'spring', 'month': 1},
            True,
        ),
        (
            'Applications are accepted for fall 2027 only.',
            {'kind': 'intakes', 'year': 2027, 'term': 'fall'},
            False,
        ),
    ],
    ids=[
        'document_unit',
        'document_type',
        'document_deadline',
        'document_valid',
        'intake_term',
        'intake_valid',
    ],
)
def test_document_and_intake_binding(quote, payload, reject):
    bundle = extraction(quote, **payload)
    accepted = bool(bundle.documents or bundle.intakes)
    assert accepted != reject, f'accepted={accepted}; issues={bundle.issues}; payload={payload}'


@pytest.mark.parametrize(
    'quote,overrides',
    [
        (
            'IELTS 7 or TOEFL 100 on a 120 point scale is required.',
            {
                'operator': 'AND',
                'criteria': [
                    {'field': 'IELTS', 'minimum': 7},
                    {'field': 'TOEFL', 'minimum': 100, 'scale': 120},
                ],
            },
        ),
        ('GRE is not required.', {'necessity': 'required', 'criteria': []}),
        (
            'IELTS 7 is required unless applicants hold an English-taught degree.',
            {
                'necessity': 'required',
                'applies_to': '',
                'criteria': [{'field': 'IELTS', 'minimum': 7}],
            },
        ),
        (
            'For the 2026 intake, IELTS 7 is required.',
            {'applicable_cycle': '2027', 'criteria': [{'field': 'IELTS', 'minimum': 7}]},
        ),
    ],
    ids=['or_to_and', 'necessity_flip', 'waiver_scope_removed', 'cycle_relabelled'],
)
def test_requirement_structure_binding(quote, overrides):
    bundle = extraction(
        quote,
        kind='requirements',
        id='r',
        title='Entry condition',
        category='language',
        text=quote,
        **overrides,
    )
    assert not bundle.requirements or bundle.issues, (
        f'Wrong structure accepted without issue: {bundle.requirements}'
    )


def test_impossible_range_rejected_by_schema():
    with pytest.raises(ValidationError):
        Criterion(field='IELTS', minimum=8, maximum=7)


def profile():
    return {
        'language': {'IELTS_status': 'has_value', 'IELTS': 7},
        'standardized_test': {},
        'education': {},
        'materials': {},
    }


def assess_synthetic(req, *, exams=None, background=None):
    """Production domain chain with memory-only repository substitutions."""
    p = SimpleNamespace(id='p', revision=1, data={'requirements': [req]})
    app = SimpleNamespace(data={'program_id': 'p'})
    with (
        patch('app.workflow_plan.get', return_value=p),
        patch(
            'app.workflow_plan.records',
            side_effect=lambda _, kind: (exams or []) if kind == 'exam' else [],
        ),
        patch(
            'app.workflow_plan.state_data',
            return_value={'standard_profile': background or profile()},
        ),
    ):
        return assess(None, app)[1][0]


def test_unreviewed_requirement_not_promoted_to_met():
    q = 'IELTS 7 is required.'
    bundle = extraction(
        q,
        kind='requirements',
        id='r',
        title='IELTS',
        category='language',
        text=q,
        necessity='required',
        criteria=[{'field': 'IELTS', 'minimum': 7}],
    )
    req = bundle.requirements[0]
    assert req['reviewed'] is False
    row = assess_synthetic(req)
    assert row['status'] == 'information_needed', row


@pytest.mark.parametrize('operator', ['AND', 'OR'])
def test_language_alternative_reaches_assessment(operator):
    q = 'IELTS 7 or TOEFL 100 on a 120 point scale is required.'
    bundle = extraction(
        q,
        kind='requirements',
        id='r',
        title='English',
        category='language',
        text=q,
        necessity='required',
        operator=operator,
        criteria=[
            {'field': 'IELTS', 'minimum': 7},
            {'field': 'TOEFL', 'minimum': 100, 'scale': 120},
        ],
    )
    req = bundle.requirements[0]
    # Explicitly confirm only the correctly transcribed alternative for control.
    req['reviewed'] = operator == 'OR'
    exams = [SimpleNamespace(id='e', revision=1, data={'type': 'TOEFL', 'status': 'none'})]
    row = assess_synthetic(req, exams=exams)
    expected = 'met' if operator == 'OR' else 'information_needed'
    assert row['status'] == expected, row


@pytest.mark.parametrize('mixed', [True, False], ids=['unrelated_negation', 'valid'])
def test_unrelated_gre_negation_does_not_remove_required_cv(mixed):
    text = 'A CV is required.' + (' GRE is not required.' if mixed else '')
    items, _ = build_items(
        {
            'requirements': [
                {
                    'id': 'r',
                    'title': 'CV',
                    'text': text,
                    'category': 'materials',
                    'necessity': 'required',
                }
            ]
        },
        [],
    )
    assert any(i['id'] == 'material:cv' for i in items), items


def test_valid_ielts_comparison_does_not_use_other_exam_score():
    data = profile()
    data['language']['IELTS'] = 6
    exams = [
        SimpleNamespace(data={'type': 'TOEFL', 'status': 'has_value', 'total': 110, 'scale': 120})
    ]
    status, _ = criterion_check({'field': 'IELTS', 'minimum': 7}, data, exams, [])
    assert status == 'missing'


def test_unsupported_exam_binding_reaches_wrong_met_result():
    q = 'IELTS 7 is required. The application fee is 120 dollars.'
    bundle = extraction(
        q,
        kind='requirements',
        id='r',
        title='English',
        category='language',
        text=q,
        necessity='required',
        criteria=[{'field': 'TOEFL', 'minimum': 7, 'scale': 120}],
    )
    req = bundle.requirements[0]
    data = profile()
    data['language']['IELTS'] = 6
    exams = [
        SimpleNamespace(
            id='e',
            revision=1,
            data={'type': 'TOEFL', 'status': 'has_value', 'total': 100, 'scale': 120},
        )
    ]
    row = assess_synthetic(req, exams=exams, background=data)
    assert row['status'] == 'information_needed', row


def test_reason_cannot_contradict_its_verified_claim():
    quote = 'IELTS 7.0 is required.'
    checked = SelectionOutput.model_validate(
        {
            'items': [
                {
                    'program_id': 'p',
                    'source_ids': ['s'],
                    'reason': 'IELTS is waived for everyone.',
                    'claims': [{'source_id': 's', 'quote': quote, 'text': quote}],
                }
            ]
        }
    ).model_dump()
    item = copy.deepcopy(checked['items'][0])
    try:
        validate_claims(
            item, {'research': {'source_ids': ['s']}}, {'s': {'url': URL, 'text': quote}}
        )
        rejected = False
    except (ContractViolation, ValidationError):
        rejected = True
    assert rejected, f'Contradictory reason passed unchanged: {item["reason"]}'


@pytest.mark.parametrize(
    'quote,key,value',
    [
        (
            'Annual tuition is 20000 USD.',
            'tuition',
            {'amount': 20000, 'currency': 'CAD', 'basis': 'annual_tuition'},
        ),
        (
            'Annual tuition is 20000 USD.',
            'tuition',
            {'amount': 20000, 'currency': 'USD', 'basis': 'total_tuition'},
        ),
        ('The programme lasts 2 years.', 'duration', {'months': 2}),
    ],
    ids=['currency', 'tuition_basis', 'duration_unit'],
)
def test_field_units_and_currency(quote, key, value):
    raw = ResearchExtractionOutput.model_validate(
        {'fields': {key: {'source_url': URL, 'quote': quote, 'value': value}}}
    ).model_dump()
    bundle = validate_extraction(raw, [{'id': 's', 'url': URL, 'text': quote}], {}, set())
    assert key not in bundle.fields or bundle.issues, bundle.fields


@pytest.mark.parametrize(
    'quote,program',
    [
        (
            'Online PhD applicants need IELTS 7.0.',
            {'title': 'On-campus Master of Computer Science', 'city': ''},
        ),
        (
            'Seattle campus applicants need IELTS 7.0.',
            {'title': 'Master of Computer Science', 'city': 'Tacoma'},
        ),
    ],
    ids=['degree_and_mode', 'campus_outside_hardcoded_list'],
)
def test_program_applicability(quote, program):
    item = {
        'source_ids': ['s'],
        'claims': [{'source_id': 's', 'quote': quote, 'text': 'IELTS 7.0 is required.'}],
    }
    with pytest.raises(ContractViolation):
        validate_claims(
            item, {**program, 'research': {'source_ids': ['s']}}, {'s': {'url': URL, 'text': quote}}
        )
