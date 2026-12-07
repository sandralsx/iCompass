"""Supervise the original web app, API, queue worker and same-origin proxy on Linux."""

import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request


def main():
    if not os.environ.get('DEEPSEEK_API_KEY', '').strip():
        raise RuntimeError('Configure DEEPSEEK_API_KEY as a runtime secret before starting.')
    port = int(os.environ.get('PORT', '8080'))
    if not 1024 <= port <= 65535 or port in {3000, 8400}:
        raise RuntimeError('PORT must be 1024..65535, excluding internal ports 3000 and 8400.')
    Path('/data').mkdir(parents=True, exist_ok=True)
    config = Path('/app/deploy/nginx.conf.template').read_text().replace('${PORT}', str(port))
    Path('/tmp/icompass-nginx.conf').write_text(config)
    children = []
    stopping = False

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def spawn(name, arguments, cwd, env=None):
        child = subprocess.Popen(arguments, cwd=cwd, env=env, start_new_session=True)
        children.append((name, child))

    def check():
        for name, child in children:
            if child.poll() is not None:
                raise RuntimeError(f'{name} exited ({child.returncode}); restarting the container.')

    def ready(url):
        deadline = time.monotonic() + 90
        while not stopping and time.monotonic() < deadline:
            check()
            try:
                with urllib.request.urlopen(url, timeout=2) as response:
                    if response.status == 200:
                        return
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(0.25)
        raise RuntimeError('Startup interrupted or readiness deadline exceeded.')

    try:
        spawn(
            'API',
            [
                sys.executable,
                '-m',
                'uvicorn',
                'app.main:app',
                '--host',
                '127.0.0.1',
                '--port',
                '8400',
                '--proxy-headers',
                '--forwarded-allow-ips',
                '127.0.0.1',
            ],
            '/app/backend',
        )
        ready('http://127.0.0.1:8400/healthz')
        spawn('Worker', [sys.executable, '-m', 'app.queue_worker'], '/app/backend')
        # The frontend never receives the model credential, even as a server env var.
        web_env = {k: v for k, v in os.environ.items() if not k.startswith('DEEPSEEK_')}
        web_env.update(PORT='3000', HOSTNAME='127.0.0.1')
        spawn('Frontend', ['node', 'server.js'], '/app/frontend', web_env)
        ready('http://127.0.0.1:3000/')
        spawn(
            'Proxy',
            ['nginx', '-c', '/tmp/icompass-nginx.conf', '-g', 'daemon off;'],
            '/app/backend',
        )
        print('iCompass web, API and Worker started.', flush=True)
        while not stopping:
            check()
            time.sleep(0.5)
    finally:
        for _, child in reversed(children):
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
        deadline = time.monotonic() + 25
        for _, child in children:
            try:
                child.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


if __name__ == '__main__':
    main()
