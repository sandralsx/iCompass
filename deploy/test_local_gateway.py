import httpx
import pytest
from starlette.testclient import TestClient

from deploy import local_gateway


@pytest.mark.parametrize(
    'path,port,method',
    [
        ('/background?from=home', 3401, 'GET'),
        ('/api/v1/auth/register', 8401, 'POST'),
        ('/healthz', 8401, 'GET'),
    ],
)
def test_public_host_body_query_and_cookies_survive_proxy(monkeypatch, path, port, method):
    original_client = httpx.AsyncClient

    def upstream(request):
        assert request.url.port == port
        assert request.headers['host'] == 'preview.trycloudflare.com'
        assert request.headers['origin'] == 'https://preview.trycloudflare.com'
        assert request.headers['x-csrf-token'] == 'synthetic-csrf'
        assert request.url.raw_path.decode() == path
        assert request.content == b'body'
        return httpx.Response(
            200,
            headers=[
                ('set-cookie', 'one=1; Secure; HttpOnly'),
                ('set-cookie', 'two=2; Secure; HttpOnly'),
            ],
            stream=httpx.ByteStream(b'original-response'),
        )

    monkeypatch.setattr(
        local_gateway.httpx,
        'AsyncClient',
        lambda **kwargs: original_client(transport=httpx.MockTransport(upstream), **kwargs),
    )
    with TestClient(local_gateway.app, base_url='https://preview.trycloudflare.com') as client:
        response = client.request(
            method,
            path,
            content=b'body',
            headers={
                'Origin': 'https://preview.trycloudflare.com',
                'X-CSRF-Token': 'synthetic-csrf',
            },
        )
    assert response.status_code == 200
    assert response.content == b'original-response'
    assert len(response.headers.get_list('set-cookie')) == 2
