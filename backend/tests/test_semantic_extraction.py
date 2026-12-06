"""Readable extraction text must not reverse the cited policy."""

import pytest
from app.agents.research_evidence import validate_extraction

URL = 'https://example.edu/apply'
QUOTE = 'A current CV is required.'


def extract(payload):
    return validate_extraction(payload, [{'id': 's', 'url': URL, 'text': QUOTE}], {}, set())


@pytest.mark.parametrize('kind', ['requirement', 'field', 'document'])
def test_readable_cv_negation_cannot_reverse_the_source(kind):
    common = {'quote': QUOTE, 'source_url': URL}
    if kind == 'requirement':
        result = extract(
            {
                'requirements': [
                    {
                        **common,
                        'id': 'cv',
                        'title': 'CV',
                        'category': 'materials',
                        'necessity': 'required',
                        'text': 'A CV is not required.',
                    }
                ]
            }
        )
        assert not result.requirements or result.requirements[0]['text'] == QUOTE
    elif kind == 'field':
        result = extract({'fields': {'documents': {**common, 'value': 'A CV is not required.'}}})
        assert not result.fields or result.fields['documents']['value'] == QUOTE
    else:
        result = extract(
            {
                'document_requirements': [
                    {
                        **common,
                        'type': 'CV',
                        'title': 'CV',
                        'prompt': 'A CV is not required.',
                        'necessity': 'required',
                    }
                ]
            }
        )
        assert not result.documents
    assert result.issues


def test_unsupported_exemption_flag_cannot_suppress_required_cv():
    result = extract(
        {
            'requirements': [
                {
                    'quote': QUOTE,
                    'source_url': URL,
                    'id': 'cv',
                    'title': 'CV',
                    'category': 'materials',
                    'necessity': 'not_accepted',
                    'text': QUOTE,
                }
            ]
        }
    )
    assert not result.requirements or result.requirements[0]['necessity'] != 'not_accepted'
    assert result.issues


@pytest.mark.parametrize('kind', ['requirement', 'document'])
def test_correct_chinese_cv_translation_is_preserved(kind):
    common = {'quote': QUOTE, 'source_url': URL, 'title': 'CV', 'necessity': 'required'}
    translated = '需要提交简历。'
    if kind == 'requirement':
        result = extract(
            {'requirements': [{**common, 'id': 'cv', 'category': 'materials', 'text': translated}]}
        )
        assert result.requirements[0]['text'] == translated
    else:
        result = extract(
            {'document_requirements': [{**common, 'type': 'CV', 'prompt': translated}]}
        )
        assert result.documents[0]['prompt'] == translated
    assert not result.issues
