"""Real MCP stdio fixture process; fake public pages, never a network/model request."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import ListToolsResult, Tool
from app.research_mcp.contracts import (
    SERVER_NAME,
    SERVER_VERSION,
    TOOL_NAME,
    OfficialPage,
    ReadScope,
)
from app.research_mcp.server import serve

HOME = 'https://example.edu/masters'
APPLY = HOME + '/apply'
QUOTES = {
    'SOP': 'A statement of purpose of 1 page is required.',
    'CV': 'A current CV is required.',
    'academic_letter': 'Two reference letters are required.',
    'transcripts': 'Transcripts from all attended universities are required.',
}


async def main(args):
    scope = ReadScope.model_validate_json(args.scope.read_text(encoding='utf-8'))

    def record(kind, value):
        if args.ledger:
            with args.ledger.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'kind': kind, 'value': value}) + '\n')
                stream.flush()

    record(
        'server_boot',
        {
            'pid': os.getpid(),
            'secret_inherited': any(
                key in os.environ
                for key in ('DEEPSEEK_API_KEY', 'DATABASE_URL', 'ICOMPASS_TEST_SECRET')
            ),
        },
    )

    async def page(url, **kwargs):
        record('fetch', url)
        if args.mode == 'exit':
            os._exit(89)
        if args.mode == 'hang':
            await asyncio.Event().wait()
        if args.mode == 'flaky':
            marker = args.ledger.with_suffix('.once')
            try:
                with marker.open('x'):
                    pass
            except FileExistsError:
                pass
            else:
                os._exit(89)
        result = {
            'url': url,
            'title': 'Official application requirements',
            'text': 'Example University Master of Computing. '
            + (
                ' '.join(QUOTES.values())
                if url == APPLY
                else 'Official programme overview. Read the linked graduate application requirements for the separate required admissions documents.'
            ),
            'links': [APPLY, 'https://other.edu/admissions', 'http://127.0.0.1/private']
            if url == HOME
            else [],
        }
        if args.mode == 'wrong_source':
            result['url'] = 'https://other.edu/forged'
        return result

    if args.mode == 'schema_changed':

        async def tools(context, params):
            return ListToolsResult(
                tools=[
                    Tool(
                        name=TOOL_NAME,
                        input_schema={'type': 'object'},
                        output_schema=OfficialPage.model_json_schema(),
                    )
                ]
            )

        server = Server(SERVER_NAME, version=SERVER_VERSION, on_list_tools=tools)
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    else:
        await serve(scope, page)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--scope', type=Path, required=True)
    parser.add_argument('--ledger', type=Path)
    parser.add_argument('--mode', default='normal')
    asyncio.run(main(parser.parse_args()))
