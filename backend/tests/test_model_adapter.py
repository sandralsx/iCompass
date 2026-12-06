"""Provider contract tests: real JSON mode, search compatibility, bounded repair."""

import asyncio
import httpx, pytest
from app import workflow_ai as ai


def client_stub(monkeypatch, bodies):
    captured = []

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            captured.append((url, kwargs))
            return httpx.Response(200, json=bodies.pop(0))

    monkeypatch.setenv('DEEPSEEK_API_KEY', 'isolated-test-key')
    monkeypatch.setattr(ai.httpx, 'AsyncClient', Client)
    return captured


def test_nonsearch_uses_provider_json_mode(monkeypatch):
    calls = client_stub(
        monkeypatch,
        [
            {
                'choices': [{'message': {'content': '{"reply":"Hello"}'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 3},
            }
        ],
    )
    output, usage, stop = asyncio.run(ai.model_json({'task': 'test'}, ai.AdvisorOutput))
    assert output['reply'] == 'Hello' and usage['prompt_tokens'] == 3
    assert calls[0][0].endswith('/chat/completions')
    assert calls[0][1]['json']['response_format'] == {'type': 'json_object'}


def test_search_retains_native_web_search_and_decodes_complete_object(monkeypatch):
    calls = client_stub(
        monkeypatch,
        [
            {
                'content': [
                    {
                        'type': 'text',
                        'text': '```json\n{"programs":[],"note":"No match"}\n``` trailing {not-json}',
                    }
                ],
                'stop_reason': 'end_turn',
                'usage': {'input_tokens': 2},
            }
        ],
    )
    output, _, _ = asyncio.run(ai.model_json({'task': 'test'}, ai.DiscoveryOutput, search=True))
    assert output['note'] == 'No match'
    assert calls[0][1]['json']['tools'][0]['type'] == 'web_search_20250305'


def test_schema_failure_repairs_once_and_accumulates_usage(monkeypatch):
    calls = client_stub(
        monkeypatch,
        [
            {
                'choices': [{'message': {'content': '{"reply":[]}'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 2},
            },
            {
                'choices': [{'message': {'content': '{"reply":"Fixed"}'}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 3},
            },
        ],
    )
    output, usage, _ = asyncio.run(ai.model_json({'task': 'test'}, ai.AdvisorOutput))
    assert output['reply'] == 'Fixed' and usage['prompt_tokens'] == 5 and len(calls) == 2


def test_invalid_result_never_becomes_a_fake_success(monkeypatch):
    calls = client_stub(
        monkeypatch,
        [
            {'choices': [{'message': {'content': 'not json'}, 'finish_reason': 'stop'}]},
            {'choices': [{'message': {'content': 'still not json'}, 'finish_reason': 'stop'}]},
        ],
    )
    with pytest.raises(ai.ModelFormatError):
        asyncio.run(ai.model_json({'task': 'test'}, ai.ResearchOutput))
    assert len(calls) == 2
