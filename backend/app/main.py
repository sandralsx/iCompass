import os
import asyncio
from contextlib import suppress
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI

from .api import build_router
from .database import Base, make_database
from .identity import IdentityStore, WorkspaceMiddleware, auth_router
from .seed import seed_programs
from .workflow_api import make_workflow_router
from .portal_api import make_portal_router
from .portal_browser import PortalBrowsers
from .program_catalog import ProgramCatalog
from .advising import ResearchJob, make_router
from sqlalchemy import select

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def create_app(database_url: str | None = None, seed: bool = True) -> FastAPI:
    portal_browsers = PortalBrowsers()
    engine, sessions = make_database(
        database_url or os.getenv("DATABASE_URL", "sqlite:///./data/icompass.db")
    )

    identities = IdentityStore(engine, seed=seed)
    catalog_default = "sqlite:///" + str(
        Path(engine.url.database)
        .resolve()
        .with_name(Path(engine.url.database).stem + "-catalog.sqlite")
    )
    catalog = ProgramCatalog(
        catalog_default if database_url else os.getenv("CATALOG_DATABASE_URL", catalog_default),
        seed=seed,
    )
    if database_url is None:
        qs_default = (
            Path(__file__).resolve().parents[3]
            / "Viaform-main/backend/data/rankings/qs_rankings.sqlite"
        )
        catalog.import_rankings(os.getenv("QS_RANKINGS_DB", str(qs_default)))

    @asynccontextmanager
    async def lifespan(_app):
        portal_browsers.enter()
        # Milestone 1 only. Replace create_all with migrations before changing a deployed schema.
        Base.metadata.create_all(engine)
        with sessions() as session:
            for job in session.scalars(
                select(ResearchJob).where(ResearchJob.status.in_(["queued", "running"]))
            ):
                job.status = "failed"
                job.error = "服务重启中断了研究任务，请重试。已有资料仍保留。"
            session.commit()
        if seed:
            with sessions() as session:
                seed_programs(session)

        async def maintain_public_catalog():
            from .workflow_web import fetch_page

            while True:
                await asyncio.sleep(
                    max(60, int(os.getenv("CATALOG_REFRESH_INTERVAL_SECONDS", "21600")))
                )
                try:
                    await catalog.revalidate_due(fetch_page)
                except Exception:
                    pass  # Read paths still enforce expiry; a later cycle can retry.

        maintenance = (
            asyncio.create_task(maintain_public_catalog())
            if database_url is None and os.getenv("CATALOG_AUTO_REFRESH", "1") == "1"
            else None
        )

        async def maintain_portal_sessions():
            while True:
                await asyncio.sleep(60)
                await portal_browsers.call('reap')

        portal_maintenance = asyncio.create_task(maintain_portal_sessions())
        yield
        portal_maintenance.cancel()
        with suppress(asyncio.CancelledError):
            await portal_maintenance
        await portal_browsers.leave()
        if maintenance:
            maintenance.cancel()
            with suppress(asyncio.CancelledError):
                await maintenance
        catalog.close()
        identities.close()
        engine.dispose()

    app = FastAPI(
        title="iCompass API",
        version="0.2.0",
        lifespan=lifespan,
        description="Guided background collection, on-demand programme research, evidence matching and application plans.",
    )
    app.state.engine = engine
    app.state.identities = identities
    app.state.catalog = catalog
    app.state.portal_browsers = portal_browsers

    @app.get("/healthz", include_in_schema=False)
    def readiness():
        # Infrastructure probes must not create anonymous workspaces or sessions.
        with engine.connect() as connection:
            connection.execute(select(1))
        return {"status": "ok"}

    app.add_middleware(WorkspaceMiddleware, store=identities)
    app.include_router(auth_router(identities))
    app.include_router(build_router(identities.factory))
    app.include_router(make_router(identities.factory))
    app.include_router(make_workflow_router(identities.factory, catalog))
    app.include_router(make_portal_router(identities.factory, portal_browsers))
    return app


app = create_app()
