"""Real SDK/stdio boundaries with fake official data, including cancellation and EOF."""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult

from app.research_mcp.client import OfficialMCPReader, ResearchMCPError, validate_result
from app.research_mcp.contracts import ReadScope
from .fixtures.mcp_research_server import HOME, APPLY
from .test_workflow import client as client, state, operation, runs

FIXTURE = Path(__file__).parent / 'fixtures' / 'mcp_research_server.py'


class FixtureReader(OfficialMCPReader):
    def __init__(self, ledger, mode='normal'):
        self.ledger, self.mode = ledger, mode

    def parameters(self, scope_file):
        original = super().parameters(scope_file)
        return original.model_copy(
            update={
                'args': [
                    str(FIXTURE),
                    '--scope',
                    str(scope_file),
                    '--ledger',
                    str(self.ledger),
                    '--mode',
                    self.mode,
                ]
            }
        )


def read(reader, trace=lambda *args: None, timeout=12):
    return asyncio.run(
        reader.read(HOME, domain='example.edu', urls=[HOME], trace=trace, timeout=timeout)
    )


def entries(path):
    return (
        [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        if path.exists()
        else []
    )


def test_real_stdio_negotiation_discovery_and_secret_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'must-not-be-inherited')
    monkeypatch.setenv('ICOMPASS_TEST_SECRET', 'must-not-be-inherited')
    events = []
    ledger = tmp_path / 'calls.jsonl'
    page = read(FixtureReader(ledger), lambda *event: events.append(event))
    assert page['url'] == HOME and page['links'] == [APPLY]
    assert {'mcp_tools_discovered', 'mcp_tool_completed'} <= {event[0] for event in events}
    discovery = next(data for name, data in events if name == 'mcp_tools_discovered')
    assert discovery['protocol'] == '2026-07-28'
    assert all(
        not item['value']['secret_inherited']
        for item in entries(ledger)
        if item['kind'] == 'server_boot'
    )
    assert 'Official programme overview' not in json.dumps(events)


def test_server_rejects_unknown_tools_extra_arguments_and_out_of_scope_urls(tmp_path):
    scope = tmp_path / 'scope.json'
    scope.write_text(
        ReadScope(domain='example.edu', urls=[HOME]).model_dump_json(), encoding='utf-8'
    )
    ledger = tmp_path / 'calls.jsonl'

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(FIXTURE), '--scope', str(scope), '--ledger', str(ledger)],
        )
        async with Client(params, cache=None) as client:
            for name, args in [
                ('delete_material', {}),
                ('read_official_page', {'url': HOME, 'domain': 'other.edu'}),
            ]:
                with pytest.raises(MCPError) as error:
                    await client.call_tool(name, args)
                assert error.value.code == -32602
            denied = await client.call_tool('read_official_page', {'url': APPLY})
            assert denied.is_error and denied.structured_content['code'] == 'url_not_authorized'

    asyncio.run(scenario())
    assert not any(item['kind'] == 'fetch' for item in entries(ledger))


def test_catalog_drift_and_wrong_source_fail_closed(tmp_path):
    for mode, code in [
        ('schema_changed', 'tool_schema_changed'),
        ('wrong_source', 'invalid_or_unavailable_official_page'),
    ]:
        ledger = tmp_path / (mode + '.jsonl')
        with pytest.raises(ResearchMCPError) as error:
            read(FixtureReader(ledger, mode))
        assert error.value.code == code
        assert len([item for item in entries(ledger) if item['kind'] == 'server_boot']) == 1


def test_missing_or_forged_structured_content_is_not_evidence():
    scope = ReadScope(domain='example.edu', urls=[HOME])
    for result in [
        CallToolResult(content=[]),
        CallToolResult(
            content=[],
            structured_content={
                'url': 'https://other.edu/p',
                'requested_url': HOME,
                'title': 'Forged',
                'text': 'x' * 100,
                'links': [],
            },
        ),
    ]:
        with pytest.raises(ResearchMCPError):
            validate_result(result, HOME, scope)


def test_dead_server_reconnect_is_bounded_and_transient_eof_can_recover(tmp_path):
    ledger = tmp_path / 'flaky.jsonl'
    assert read(FixtureReader(ledger, 'flaky'))['url'] == HOME
    assert len([item for item in entries(ledger) if item['kind'] == 'server_boot']) == 2
    ledger = tmp_path / 'dead.jsonl'
    with pytest.raises(ResearchMCPError):
        read(FixtureReader(ledger, 'exit'))
    assert len([item for item in entries(ledger) if item['kind'] == 'server_boot']) == 2


def process_alive(pid):
    if os.name == 'nt':
        import pywintypes
        import win32api
        import win32process

        try:
            handle = win32api.OpenProcess(0x1000, False, pid)
        except pywintypes.error:
            return False
        try:
            return win32process.GetExitCodeProcess(handle) == 259
        finally:
            handle.Close()
    return Path('/proc', str(pid)).exists()


def test_timeout_and_cancellation_reap_the_stdio_server(tmp_path):
    ledger = tmp_path / 'timeout.jsonl'
    with pytest.raises(ResearchMCPError):
        read(FixtureReader(ledger, 'hang'), timeout=4)

    async def scenario():
        reader = FixtureReader(tmp_path / 'cancel.jsonl', 'hang')
        task = asyncio.create_task(
            reader.read(
                HOME, domain='example.edu', urls=[HOME], trace=lambda *args: None, timeout=20
            )
        )
        for _ in range(100):
            if any(item['kind'] == 'fetch' for item in entries(reader.ledger)):
                break
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    pids = [
        item['value']['pid']
        for path in [ledger, tmp_path / 'cancel.jsonl']
        for item in entries(path)
        if item['kind'] == 'server_boot'
    ]
    assert pids
    for _ in range(30):
        if all(not process_alive(pid) for pid in pids):
            break
        time.sleep(0.05)
    assert all(not process_alive(pid) for pid in pids)


def test_research_api_uses_stdio_and_saves_only_verified_materials(client, monkeypatch, tmp_path):
    from app.agents import research
    from .fixtures.mcp_research_server import QUOTES

    monkeypatch.setenv('ICOMPASS_RESEARCH_ENGINE', 'harness')
    monkeypatch.setenv('ICOMPASS_RESEARCH_TRANSPORT', 'mcp')
    state(client)
    program = client.post(
        '/api/v1/workflow/programs/import',
        json={
            'official_url': APPLY,
            'university': 'Example University',
            'title': 'Master of Computing',
            'country': 'US',
        },
    ).json()
    ledger = tmp_path / 'api-mcp.jsonl'
    monkeypatch.setattr(research, 'OfficialMCPReader', lambda: FixtureReader(ledger))

    async def forbidden(*args, **kwargs):
        raise AssertionError('The MCP path must not use the in-process web reader')

    monkeypatch.setattr(runs, 'fetch_page', forbidden)

    async def model(context, schema, **kwargs):
        return (
            {
                'fields': {},
                'requirements': [],
                'intakes': [],
                'summary': 'Verified fixture',
                'document_requirements': [
                    {
                        'type': typ,
                        'title': typ,
                        'prompt': quote,
                        'source_url': APPLY,
                        'quote': quote,
                        'necessity': 'required',
                    }
                    for typ, quote in QUOTES.items()
                ],
            },
            {'input_tokens': 30},
            'stop',
        )

    monkeypatch.setattr(runs, 'model_json', model)
    job = operation(client, 'research', {'program_id': program['id'], 'purpose': 'materials'})
    assert job['status'] == 'succeeded', job
    assert job['result']['runtime']['tool_transport'] == 'mcp'
    saved = state(client)['records']
    assert {row['data']['type'] for row in saved['document_requirement']} == set(QUOTES)
    sources = [row for row in saved['source'] if row['id'] in job['result']['source_ids']]
    assert len(sources) == 1 and sources[0]['data']['tool_transport'] == 'mcp'
    trace = client.get('/api/v1/workflow/runs/' + job['id'] + '/trace').json()
    assert 'mcp_tools_discovered' in {event['event'] for event in trace['events']}
    assert len([item for item in entries(ledger) if item['kind'] == 'fetch']) == 1
