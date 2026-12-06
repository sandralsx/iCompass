"""Official SDK MCP server. stdout is reserved for stdio JSON-RPC messages."""

import argparse
import asyncio
import json
from pathlib import Path

import httpx
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from mcp.types import (
    CallToolResult,
    INVALID_PARAMS,
    ListToolsResult,
    TextContent,
    Tool,
    ToolAnnotations,
)
from pydantic import ValidationError

from ..context.builder import byte_estimate
from ..workflow_web import fetch_page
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


def create_server(scope: ReadScope, reader=fetch_page):
    allowed = set(scope.urls)
    descriptor = Tool(
        name=TOOL_NAME,
        description='Read one authorized official admissions page.',
        input_schema=ReadPageRequest.model_json_schema(),
        output_schema=OfficialPage.model_json_schema(),
        annotations=ToolAnnotations(
            read_only_hint=True, destructive_hint=False, idempotent_hint=True
        ),
    )

    async def list_tools(context, params):
        return ListToolsResult(tools=[descriptor])

    def failed(code, retryable=False):
        failure = ToolFailure(code=code, retryable=retryable).model_dump()
        return CallToolResult(
            is_error=True,
            content=[TextContent(type='text', text=json.dumps(failure))],
            structured_content=failure,
        )

    async def call_tool(context, params):
        if params.name != TOOL_NAME:
            raise MCPError(INVALID_PARAMS, 'Unknown research tool.')
        try:
            request = ReadPageRequest.model_validate(params.arguments or {})
        except ValidationError:
            raise MCPError(INVALID_PARAMS, 'Invalid research tool arguments.') from None
        if request.url not in allowed:
            return failed('url_not_authorized')
        try:
            scope.check(request.url)
            raw = await reader(request.url, allowed_domain=scope.domain)
            page = checked_page(raw, request.url, scope)
            result = page.model_dump(mode='json')
            if byte_estimate(result) > MAX_RESULT_BYTES:
                return failed('result_too_large')
        except (httpx.HTTPError, OSError, asyncio.TimeoutError):
            return failed('network_unavailable', retryable=True)
        except ValueError:
            return failed('invalid_or_unavailable_official_page')
        allowed.update(page.links)
        return CallToolResult(
            content=[TextContent(type='text', text=json.dumps(result, ensure_ascii=False))],
            structured_content=result,
        )

    return Server(
        SERVER_NAME,
        version=SERVER_VERSION,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        get_tool_input_schema=lambda name: descriptor.input_schema if name == TOOL_NAME else None,
    )


async def serve(scope, reader=fetch_page):
    server = create_server(scope, reader)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--scope', type=Path, required=True)
    args = parser.parse_args()
    if args.scope.stat().st_size > 700000:
        raise ValueError('Scope file exceeds its size limit.')
    scope = ReadScope.model_validate_json(args.scope.read_text(encoding='utf-8'))
    asyncio.run(serve(scope))
