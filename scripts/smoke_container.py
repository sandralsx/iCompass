"""Exercise the Linux image without making any external model calls."""

import http.client
import json
import subprocess
import time


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True).strip()


def request(path, method='GET', payload=None, cookie=None, csrf=None):
    connection = http.client.HTTPConnection('127.0.0.1', 18080, timeout=10)
    headers = {
        'Host': 'icompass.example',
        'Origin': 'https://icompass.example',
        'X-Forwarded-Proto': 'https',
        'Content-Type': 'application/json',
    }
    if cookie:
        headers['Cookie'] = cookie
    if csrf:
        headers['X-CSRF-Token'] = csrf
    connection.request(method, path, None if payload is None else json.dumps(payload), headers)
    response = connection.getresponse()
    body = response.read()
    status, cookie_header = response.status, response.getheader('Set-Cookie')
    connection.close()
    return status, cookie_header, body


def ready():
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        try:
            if request('/healthz')[0] == 200:
                return
        except OSError:
            pass
        time.sleep(1)
    raise AssertionError('Container did not become ready.')


def main():
    name = 'icompass-smoke'
    volume = 'icompass-smoke-data'
    docker('volume', 'create', volume)
    try:
        docker(
            'run',
            '-d',
            '--name',
            name,
            '-p',
            '127.0.0.1:18080:8080',
            '-v',
            volume + ':/data',
            '-e',
            'DEEPSEEK_API_KEY=synthetic-not-a-key',
            'icompass:smoke',
        )
        ready()
        assert request('/')[0] == 200
        status, cookie, body = request('/api/v1/auth/session')
        assert status == 200 and 'Secure' in cookie and 'HttpOnly' in cookie
        cookie = cookie.split(';', 1)[0]
        identity = json.loads(body)
        status, _, _ = request(
            '/api/v1/advising/state', 'PATCH', {'profile_step': 2}, cookie, identity['csrf_token']
        )
        assert status == 200, 'Host-preserving proxy must allow valid same-origin writes.'
        assert request('/api/v1/advising/state', 'PATCH', {'profile_step': 3}, cookie)[0] == 403
        docker('restart', '--time', '30', name)
        ready()
        status, _, body = request('/api/v1/auth/session', cookie=cookie)
        assert status == 200 and json.loads(body)['workspace_id'] == identity['workspace_id']
        status, _, body = request('/api/v1/advising/state', cookie=cookie)
        assert status == 200 and json.loads(body)['profile_step'] == 2
        docker(
            'exec',
            name,
            'python',
            '-c',
            'from pathlib import Path; import os,signal; '
            'pids=[int(p.name) for p in Path("/proc").iterdir() if p.name.isdigit() '
            'and (p/"cmdline").exists() '
            'and (p/"cmdline").read_bytes().split(b"\\0")[1:]=='
            '[b"-m",b"app.queue_worker",b""]]; '
            'assert len(pids)==1,pids; os.kill(pids[0],signal.SIGKILL)',
        )
        deadline = time.monotonic() + 40
        while docker('inspect', '-f', '{{.State.Running}}', name) == 'true':
            assert time.monotonic() < deadline, 'Dead Worker must stop the whole container.'
            time.sleep(1)
        assert docker('inspect', '-f', '{{.State.ExitCode}}', name) != '0'
        print(
            'PASS: original page, secure cookie, CSRF, disk/session persistence and Worker failure.'
        )
    finally:
        subprocess.run(['docker', 'logs', '--tail', '60', name], check=False)
        subprocess.run(['docker', 'rm', '-f', name], check=False)
        subprocess.run(['docker', 'volume', 'rm', volume], check=False)


if __name__ == '__main__':
    main()
