"""API/Worker stores must not initialize the same SQLite schema concurrently."""

from concurrent.futures import ThreadPoolExecutor
import threading
import time

from sqlalchemy import event, select
from sqlalchemy.engine import Engine

from app.database import make_database
from app.identity import IdentityStore
from app.models import Program


def test_independent_stores_serialize_first_workspace_initialization(tmp_path):
    engine, _ = make_database(f'sqlite:///{tmp_path / "legacy.sqlite"}')
    stores = [IdentityStore(engine), IdentityStore(engine)]
    workspace = 'a' * 32
    first_ddl = threading.Event()

    def pause_first_create(connection, cursor, statement, parameters, context, many):
        if statement.lstrip().startswith('CREATE TABLE') and not first_ddl.is_set():
            first_ddl.set()
            # Keep the first create pending while the independent store starts.
            time.sleep(0.3)

    event.listen(Engine, 'before_cursor_execute', pause_first_create)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            api = pool.submit(stores[0].workspace_factory, workspace)
            assert first_ddl.wait(timeout=5)
            worker = pool.submit(stores[1].workspace_factory, workspace)
            factories = [api.result(timeout=10), worker.result(timeout=10)]
        for factory in factories:
            with factory() as session:
                ids = list(session.scalars(select(Program.id)))
                assert ids and len(ids) == len(set(ids))
        assert stores[0].pools[workspace][0].url == stores[1].pools[workspace][0].url
    finally:
        event.remove(Engine, 'before_cursor_execute', pause_first_create)
        for store in stores:
            for database, _ in store.pools.values():
                database.dispose()
        engine.dispose()
