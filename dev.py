"""Start the local API, queue Worker and frontend with isolated release ports."""

import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent


def main():
    python = ROOT / 'backend/.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
    node = shutil.which('node')
    if not python.exists() or not npm or not node:
        sys.exit('Install backend/.venv and Node.js 22+ / npm. See README.md.')
    major = int(
        subprocess.check_output([node, '--version'], text=True).strip().lstrip('v').split('.')[0]
    )
    if major < 22:
        sys.exit('Node.js 22+ is required. Update the Node version on PATH.')
    if not (ROOT / 'frontend/node_modules').is_dir():
        sys.exit('Run npm --prefix frontend ci first.')
    env = {
        **os.environ,
        'API_INTERNAL_URL': 'http://127.0.0.1:8400',
        'DATABASE_URL': 'sqlite:///' + (ROOT / 'backend/data/icompass.db').as_posix(),
        'CATALOG_DATABASE_URL': 'sqlite:///'
        + (ROOT / 'backend/data/icompass-catalog.sqlite').as_posix(),
        'QS_RANKINGS_DB': str(ROOT / 'backend/data/qs_rankings.sqlite'),
        'ICOMPASS_EXECUTION_MODE': 'queue',
        'ICOMPASS_RESEARCH_ENGINE': 'harness',
        'ICOMPASS_RESEARCH_TRANSPORT': 'mcp',
        'CATALOG_AUTO_REFRESH': '0',
    }
    jobs = [
        (
            [str(python), '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8400'],
            ROOT / 'backend',
        ),
        ([str(python), '-m', 'app.queue_worker'], ROOT / 'backend'),
        ([npm, 'run', 'dev', '--', '--port', '3400'], ROOT / 'frontend'),
    ]
    processes = []
    try:
        for command, cwd in jobs:
            processes.append(
                subprocess.Popen(command, cwd=cwd, env=env, start_new_session=os.name != 'nt')
            )
        print(
            'iCompass: http://127.0.0.1:3400 | API: http://127.0.0.1:8400/docs | Ctrl+C to stop.',
            flush=True,
        )
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
        if any(p.returncode not in (None, 0) for p in processes):
            raise SystemExit('A service stopped; inspect the output above.')
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is not None:
                continue
            if os.name == 'nt':
                subprocess.run(
                    ['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True
                )
            else:
                os.killpg(process.pid, signal.SIGTERM)
        for process in processes:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == '__main__':
    main()
