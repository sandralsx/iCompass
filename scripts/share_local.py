"""Run an isolated original iCompass instance behind a temporary public tunnel."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / '.tmp/live-preview'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--node', default=shutil.which('node'))
    parser.add_argument('--cloudflared', default=shutil.which('cloudflared'))
    parser.add_argument('--env-file', type=Path, default=ROOT / 'backend/.env')
    parser.add_argument('--build-dir', default='.next')
    parser.add_argument('--stop', action='store_true')
    args = parser.parse_args()
    STATE.mkdir(parents=True, exist_ok=True)
    stop_file = STATE / 'stop'
    if args.stop:
        stop_file.touch()
        print('Requested preview shutdown; the private local application is unaffected.')
        return
    if not args.node or not args.cloudflared:
        parser.error('Provide Node.js 22+ and the official cloudflared executable.')
    major = int(
        subprocess.check_output([args.node, '--version'], text=True).strip()[1:].split('.')[0]
    )
    build = (ROOT / 'frontend' / args.build_dir).resolve()
    if build.parent != (ROOT / 'frontend').resolve():
        parser.error('The build directory must be directly inside frontend/.')
    if major < 22 or not (build / 'BUILD_ID').exists():
        parser.error('Node.js 22+ and a completed frontend production build are required.')
    standalone = build / 'standalone'
    if not (standalone / 'server.js').exists():
        parser.error('Build the frontend with standalone output first.')
    shutil.copytree(ROOT / 'frontend/public', standalone / 'public', dirs_exist_ok=True)
    shutil.copytree(build / 'static', standalone / build.name / 'static', dirs_exist_ok=True)
    settings = dotenv_values(args.env_file) if args.env_file.exists() else {}
    model_env = {k: os.getenv(k) or settings.get(k) for k in ('DEEPSEEK_API_KEY', 'DEEPSEEK_MODEL')}
    if not (model_env['DEEPSEEK_API_KEY'] or '').strip():
        parser.error(
            'Configure a backend DEEPSEEK_API_KEY. It will never be written into preview state.'
        )
    stop_file.unlink(missing_ok=True)
    state_path = STATE / 'state.json'
    if state_path.exists():
        previous = json.loads(state_path.read_text())
        if previous.get('status') == 'running':
            parser.error(
                'A preview is already recorded as running. Stop it before starting another.'
            )
    data = STATE / 'data'
    data.mkdir(exist_ok=True)
    env = {
        **os.environ,
        **{k: v for k, v in model_env.items() if v},
        'DATABASE_URL': 'sqlite:///' + (data / 'icompass.db').as_posix(),
        'CATALOG_DATABASE_URL': 'sqlite:///' + (data / 'catalog.sqlite').as_posix(),
        'QS_RANKINGS_DB': str(data / 'no-rankings.sqlite'),
        'ICOMPASS_EXECUTION_MODE': 'queue',
        'ICOMPASS_RESEARCH_ENGINE': 'harness',
        'ICOMPASS_RESEARCH_TRANSPORT': 'mcp',
        'ICOMPASS_COOKIE_NAME': 'icompass_preview_session',
        'COOKIE_SECURE': '1',
        'CATALOG_AUTO_REFRESH': '0',
        'ICOMPASS_DEMO_CATALOG': '1',
        'NEXT_TELEMETRY_DISABLED': '1',
        'PYTHONUNBUFFERED': '1',
    }
    children, logs = [], []
    stopping = False
    state = {'status': 'starting', 'url': None, 'pid': os.getpid(), 'data_dir': str(data)}

    def save():
        temporary = state_path.with_suffix('.new')
        temporary.write_text(json.dumps(state, indent=2), encoding='utf-8')
        temporary.replace(state_path)

    def stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    def spawn(name, command, cwd, child_env=env, pipe=False):
        log = (STATE / (name + '.log')).open('w', encoding='utf-8')
        logs.append(log)
        child = subprocess.Popen(
            command,
            cwd=cwd,
            env=child_env,
            stdout=subprocess.PIPE if pipe else log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
            start_new_session=os.name != 'nt',
        )
        children.append((name, child))
        return child, log

    def check():
        for name, child in children:
            if child.poll() is not None:
                raise RuntimeError(f'{name} stopped; see its log in .tmp/live-preview.')

    def ready(url):
        deadline = time.monotonic() + 90
        while not stopping and not stop_file.exists() and time.monotonic() < deadline:
            check()
            try:
                with urllib.request.urlopen(url, timeout=2) as response:
                    if response.status == 200:
                        return
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(0.3)
        raise RuntimeError('Service startup stopped or exceeded 90 seconds.')

    save()
    try:
        spawn(
            'api',
            [
                sys.executable,
                '-m',
                'uvicorn',
                'app.main:app',
                '--host',
                '127.0.0.1',
                '--port',
                env.get('PREVIEW_API_PORT', '8401'),
                '--proxy-headers',
                '--forwarded-allow-ips',
                '127.0.0.1',
            ],
            ROOT / 'backend',
        )
        ready('http://127.0.0.1:' + env.get('PREVIEW_API_PORT', '8401') + '/healthz')
        spawn('worker', [sys.executable, '-m', 'app.queue_worker'], ROOT / 'backend')
        web_env = {k: v for k, v in env.items() if not k.startswith('DEEPSEEK_')}
        web_env.update(PORT=env.get('PREVIEW_WEB_PORT', '3401'), HOSTNAME='127.0.0.1')
        spawn('frontend', [args.node, 'server.js'], standalone, web_env)
        ready('http://127.0.0.1:' + env.get('PREVIEW_WEB_PORT', '3401') + '/')
        spawn(
            'gateway',
            [
                sys.executable,
                '-m',
                'uvicorn',
                'deploy.local_gateway:app',
                '--host',
                '127.0.0.1',
                '--port',
                env.get('PREVIEW_PORT', '3402'),
            ],
            ROOT,
            {k: v for k, v in env.items() if not k.startswith('DEEPSEEK_')},
        )
        origin = 'http://127.0.0.1:' + env.get('PREVIEW_PORT', '3402')
        ready(origin + '/healthz')
        tunnel, log = spawn(
            'tunnel',
            [
                args.cloudflared,
                'tunnel',
                '--no-autoupdate',
                '--protocol',
                'http2',
                '--metrics',
                '127.0.0.1:0',
                '--management-diagnostics=false',
                '--url',
                origin,
            ],
            ROOT,
            {k: v for k, v in env.items() if not k.startswith('DEEPSEEK_')},
            True,
        )

        def observe():
            for raw in iter(tunnel.stdout.readline, b''):
                line = raw.decode('utf-8', errors='replace')
                log.write(line)
                log.flush()
                match = re.search(r'https://[a-z0-9-]+\.trycloudflare\.com\b', line)
                if match and not state['url']:
                    state.update(status='running', url=match.group())
                    save()
                    print('Temporary original iCompass: ' + state['url'], flush=True)

        reader = threading.Thread(target=observe, daemon=True)
        reader.start()
        deadline = time.monotonic() + 60
        while not stopping and not stop_file.exists():
            check()
            if not state['url'] and time.monotonic() > deadline:
                raise RuntimeError('Tunnel did not return an address within 60 seconds.')
            time.sleep(0.5)
    finally:
        for _, child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for _, child in children:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        for log in logs:
            log.close()
        state['status'] = 'stopped'
        save()


if __name__ == '__main__':
    main()
