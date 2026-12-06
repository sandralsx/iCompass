"""Run with python -m app.queue_worker; no HTTP service or browser dependency."""

import asyncio
import os
import logging
import uuid
from contextlib import suppress
from pathlib import Path

from dotenv import load_dotenv

from .task_queue import claim, fenced_factory, finish, heartbeat


async def execute_lease(factory, lease):
    from .workflow_runs import execute_run

    task = asyncio.create_task(execute_run(lease.run_id, fenced_factory(factory, lease)))

    async def pulse():
        while not task.done():
            await asyncio.sleep(5)
            try:
                owned = heartbeat(factory, lease)
            except Exception:
                owned = False
                logging.getLogger(__name__).warning(
                    'Queue heartbeat failed; cancelling the current lease.'
                )
            if not owned:
                task.cancel()
                return

    monitor = asyncio.create_task(pulse())
    try:
        await task
    finally:
        monitor.cancel()
        with suppress(asyncio.CancelledError):
            await monitor
        finish(factory, lease)
    # execute_run handles task cancellation for API stops; preserve cancellation of the
    # worker's outer loop as well, so Ctrl+C actually exits after releasing its lease.
    if asyncio.current_task().cancelling():
        raise asyncio.CancelledError


async def serve():
    # Load all ORM models without importing app.main (which starts an unrelated app).
    from . import workflow_runs  # noqa: F401 -- register ORM/runtime models
    from .database import make_database
    from .identity import IdentityStore
    from .program_catalog import ProgramCatalog
    from .task_queue import queued_mode

    if not queued_mode():
        raise RuntimeError('Set ICOMPASS_EXECUTION_MODE=queue to start the independent worker.')
    engine, _ = make_database(os.getenv('DATABASE_URL', 'sqlite:///./data/icompass.db'))
    store = IdentityStore(engine, seed=False)
    catalog = ProgramCatalog(
        os.getenv(
            'CATALOG_DATABASE_URL',
            'sqlite:///'
            + str(Path(engine.url.database).resolve().with_name('icompass-catalog.sqlite')),
        ),
        seed=False,
    )
    worker = uuid.uuid4().hex
    offset = 0
    print('iCompass independent queue worker ready: ' + worker, flush=True)
    try:
        while True:
            with store.connect() as db:
                workspaces = [
                    r['id'] for r in db.execute('SELECT id FROM workspaces ORDER BY created,id')
                ]
            ordered = workspaces[offset:] + workspaces[:offset]
            claimed = False
            for workspace in ordered:
                try:
                    factory = store.workspace_factory(workspace)
                    lease = claim(factory, worker)
                except Exception:
                    logging.getLogger(__name__).warning(
                        'A workspace queue is unavailable; retrying on the next poll.'
                    )
                    continue
                if lease:

                    def scoped():
                        session = factory()
                        session.info['catalog'] = catalog
                        return session

                    await execute_lease(scoped, lease)
                    offset = (workspaces.index(workspace) + 1) % max(1, len(workspaces))
                    claimed = True
                    break
            if not claimed:
                await asyncio.sleep(1)
    finally:
        catalog.close()
        store.close()
        engine.dispose()


if __name__ == '__main__':
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
