"""Synthetic responses shared by tests/replay, without importing the HTTP app."""

from app import workflow_runs as runs
from .mcp_research_server import QUOTES


def mock_models(monkeypatch, *, bad_source=False, fail_program=None):
    contexts = []

    async def page(url, **kwargs):
        if fail_program and url == fail_program:
            raise ValueError('Synthetic unavailable page')
        return {
            'url': url,
            'title': 'Official requirements',
            'text': ' '.join(QUOTES.values()),
            'links': [],
        }

    async def model(context, schema, **kwargs):
        contexts.append((schema.__name__, context))
        if schema.__name__ == 'ResearchExtractionOutput':
            url = context['pages'][0]['url']
            return (
                {
                    'document_requirements': [
                        {
                            'type': typ,
                            'title': typ,
                            'prompt': quote,
                            'source_url': url,
                            'quote': quote,
                            'necessity': 'required',
                        }
                        for typ, quote in QUOTES.items()
                    ]
                },
                {'input_tokens': 10},
                'stop',
            )
        if schema.__name__ == 'SelectionOutput':
            return (
                {
                    'items': [
                        {
                            'program_id': p['id'],
                            'reason': 'Compare the supplied official evidence.',
                            'unknowns': ['Academic fit needs review.'],
                            'source_ids': ['unowned']
                            if bad_source
                            else p['research']['source_ids'],
                        }
                        | {
                            'claims': [
                                {
                                    'text': 'A current CV is required.',
                                    'quote': QUOTES['CV'],
                                    'source_id': p['research']['source_ids'][0],
                                }
                            ]
                            if p['research']['source_ids']
                            else []
                        }
                        for p in context['programs']
                    ]
                },
                {'input_tokens': 5},
                'stop',
            )
        if schema.__name__ == 'ApplicationOutput':
            return (
                {
                    'tasks': [
                        {
                            'requirement_id': r['id'],
                            'action': 'prepare',
                            'note': 'Prepare according to the supplied requirement.',
                        }
                        for r in context['requirements']
                    ]
                },
                {'input_tokens': 7},
                'stop',
            )
        if schema.__name__ == 'WritingOutput':
            return (
                {
                    'content': 'A proposed draft.',
                    'feedback': 'Review the facts.',
                    'used_material_ids': [],
                    'questions': [],
                    'customization': [],
                },
                {'input_tokens': 9},
                'stop',
            )
        raise AssertionError(schema.__name__)

    monkeypatch.setattr(runs, 'model_json', model)
    monkeypatch.setattr(runs, 'fetch_page', page)
    return contexts
