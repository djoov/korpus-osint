"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api import health
from app.api.errors import register_error_handlers
from app.cases.router import router as cases_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import install_request_guards
from app.db.session import build_engine, build_session_factory
from app.feeds.router import router as feeds_router
from app.jobs.registry import build_handlers
from app.jobs.worker import Worker
from app.sources.router import router as sources_router
from app.storage.blobs import LocalBlobStore

API_PREFIX = "/api"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    blob_store = LocalBlobStore(settings.storage_dir)
    worker = Worker(
        session_factory,
        build_handlers(settings, blob_store),
        threads=settings.worker_threads,
        poll_interval_s=settings.worker_poll_interval_s,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        worker.start()
        try:
            yield
        finally:
            worker.stop()
            engine.dispose()

    app = FastAPI(title="Korpus API", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.blob_store = blob_store
    app.state.worker = worker

    register_error_handlers(app)
    install_request_guards(app, settings.allowed_hosts)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(cases_router, prefix=API_PREFIX)
    app.include_router(sources_router, prefix=API_PREFIX)
    app.include_router(feeds_router, prefix=API_PREFIX)
    return app
