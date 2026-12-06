"""A real stdio MCP hop, scoped to discovered official URLs; no private env inheritance."""

import asyncio
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path

from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError

from ..context.builder import byte_estimate
from ..task_queue import LeaseLost
from .contracts import (
    MAX_RESULT_BYTES,
    SERVER_NAME,
    SERVER_VERSION,
    TOOL_NAME,
    OfficialPage,
    ReadPageRequest,
    ReadScope,
    ToolFailure,
    checked_page,
)


class ResearchMCPError(ValueError):
    def __init__(self, code, retryable=False):
        super().__init__('官网研究工具暂未完成，请稍后重试或核对官方页面。')
        self.code, self.retryable = code, retryable


def schema_digest(schema):
    return hashlib.sha256(
        json.dumps(schema, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def normalized_failure(error):
    leaves = []

    def visit(item):
        if isinstance(item, BaseExceptionGroup):
            for nested in item.exceptions:
                visit(nested)
        else:
            leaves.append(item)

    visit(error)
    # AnyIO may wrap a user exception during transport cleanup. Preserve a policy
    # rejection (and lease revocation) instead of retrying it as a broken connection.
    for item in leaves:
        if isinstance(item, LeaseLost):
            raise item
    for item in leaves:
        if isinstance(item, ResearchMCPError):
            return item
    for item in leaves:
        if isinstance(item, MCPError):
            return ResearchMCPError(
                'protocol_error', retryable=item.code not in {-32600, -32601, -32602}
            )
    return ResearchMCPError('transport_unavailable', retryable=True)


def validate_catalog(result):
    if result.next_cursor or len(result.tools) != 1 or result.tools[0].name != TOOL_NAME:
        raise ResearchMCPError('unexpected_tool_catalog')
    tool = result.tools[0]
    if schema_digest(tool.input_schema) != schema_digest(
        ReadPageRequest.model_json_schema()
    ) or schema_digest(tool.output_schema) != schema_digest(OfficialPage.model_json_schema()):
        raise ResearchMCPError('tool_schema_changed')


def validate_result(result, url, scope):
    if result.is_error:
        try:
            failure = ToolFailure.model_validate(result.structured_content)
        except ValueError:
            raise ResearchMCPError('invalid_tool_error') from None
        raise ResearchMCPError(failure.code, failure.retryable)
    if not isinstance(result.structured_content, dict):
        raise ResearchMCPError('missing_structured_result')
    if byte_estimate(result.structured_content) > MAX_RESULT_BYTES:
        raise ResearchMCPError('result_too_large')
    try:
        page = checked_page(result.structured_content, url, scope)
    except ValueError:
        raise ResearchMCPError('invalid_tool_result') from None
    return page.model_dump(mode='json')


class OfficialMCPReader:
    # The command is deployment-owned Python code, never a model/user-provided executable.
    def parameters(self, scope_file):
        return StdioServerParameters(
            command=sys.executable,
            args=['-m', 'app.research_mcp.server', '--scope', str(scope_file)],
            cwd=Path(__file__).resolve().parents[2],
            env={'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1'},
        )

    async def read(self, url, *, domain, urls, trace, timeout=40):
        scope = ReadScope(domain=domain, urls=list(dict.fromkeys(urls)))
        ReadPageRequest(url=url)
        if url not in scope.urls:
            raise ResearchMCPError('url_not_authorized')
        for attempt in (1, 2):
            started = time.monotonic()
            trace('mcp_call_started', {'tool': TOOL_NAME, 'transport': 'stdio', 'attempt': attempt})
            try:
                # One bounded child per page call avoids sharing task scope across workspaces
                # and lets cancellation deterministically close its process tree.
                with tempfile.TemporaryDirectory(prefix='icompass-mcp-') as directory:
                    scope_file = Path(directory) / 'scope.json'
                    scope_file.write_text(scope.model_dump_json(), encoding='utf-8')
                    async with asyncio.timeout(timeout):
                        async with Client(
                            stdio_client(self.parameters(scope_file)),
                            cache=None,
                            read_timeout_seconds=timeout,
                        ) as client:
                            info = client.server_info
                            if (
                                not info
                                or info.name != SERVER_NAME
                                or info.version != SERVER_VERSION
                            ):
                                raise ResearchMCPError('unexpected_server_identity')
                            catalog = await client.list_tools()
                            validate_catalog(catalog)
                            trace(
                                'mcp_tools_discovered',
                                {
                                    'server': info.name,
                                    'version': info.version,
                                    'protocol': client.protocol_version,
                                    'tools': [t.name for t in catalog.tools],
                                    'schema_digest': schema_digest(catalog.tools[0].input_schema),
                                },
                            )
                            result = await client.call_tool(TOOL_NAME, {'url': url})
                            page = validate_result(result, url, scope)
                trace(
                    'mcp_tool_completed',
                    {
                        'tool': TOOL_NAME,
                        'attempt': attempt,
                        'elapsed_ms': round((time.monotonic() - started) * 1000),
                        'result_bytes': byte_estimate(page),
                    },
                )
                return page
            except Exception as error:
                # Do not leak child stderr, tool bodies, addresses or credentials into the UI.
                failure = normalized_failure(error)
            trace(
                'mcp_call_failed',
                {
                    'tool': TOOL_NAME,
                    'attempt': attempt,
                    'code': failure.code,
                    'retryable': failure.retryable,
                },
            )
            if not failure.retryable or attempt == 2:
                raise failure
