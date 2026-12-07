"""Same-origin gateway for the original application during a temporary preview."""

from contextlib import asynccontextmanager
import os

import httpx
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import StreamingResponse
from starlette.routing import Route

HOP_HEADERS = {
    b'connection',
    b'keep-alive',
    b'proxy-authenticate',
    b'proxy-authorization',
    b'te',
    b'trailer',
    b'transfer-encoding',
    b'upgrade',
}


@asynccontextmanager
async def lifespan(app):
    async with httpx.AsyncClient(timeout=480, trust_env=False) as client:
        app.state.client = client
        yield


async def proxy(request: Request):
    api = request.url.path.startswith('/api/') or request.url.path == '/healthz'
    port = (
        os.environ.get('PREVIEW_API_PORT', '8401')
        if api
        else os.environ.get('PREVIEW_WEB_PORT', '3401')
    )
    # Preserve public Host so the original backend's Origin/CSRF check still applies.
    headers = [(k, v) for k, v in request.headers.raw if k not in HOP_HEADERS]
    target = httpx.URL(f'http://127.0.0.1:{int(port)}').copy_with(
        raw_path=request.scope.get('raw_path', request.url.path.encode())
        + (b'?' + request.scope['query_string'] if request.scope['query_string'] else b'')
    )
    client = request.app.state.client
    upstream = await client.send(
        client.build_request(request.method, target, headers=headers, content=await request.body()),
        stream=True,
    )
    response = StreamingResponse(
        upstream.aiter_raw(),
        status_code=upstream.status_code,
        background=BackgroundTask(upstream.aclose),
    )
    response.raw_headers = [(k, v) for k, v in upstream.headers.raw if k.lower() not in HOP_HEADERS]
    return response


app = Starlette(
    routes=[
        Route(
            '/{path:path}',
            proxy,
            methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
        )
    ],
    lifespan=lifespan,
)
