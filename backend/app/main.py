"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.api import health, system
from app.api.errors import register_error_handlers
from app.cases.router import router as cases_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.security import install_request_guards
from app.db.session import build_engine, build_session_factory
from app.discovery.jobs import DiscoverSearchHandler
from app.discovery.registry import build_providers
from app.discovery.router import router as discovery_router
from app.feeds.router import router as feeds_router
from app.jobs.registry import build_fetcher, build_handlers
from app.jobs.worker import Worker
from app.rag.gate import ModelGate
from app.rag.indexing import IndexProgress
from app.rag.inquiries import router as inquiries_router
from app.rag.ollama import OllamaEmbeddingProvider, OllamaGenerationProvider
from app.rag.progress import AnswerProgress
from app.rag.providers import build_chain
from app.rag.router import router as index_router
from app.sources.router import router as sources_router
from app.storage.blobs import LocalBlobStore

API_PREFIX = "/api"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    blob_store = LocalBlobStore(settings.storage_dir)
    # One provider per process, so embedding calls are serialized (RAG_DESIGN.md §3).
    embedding_provider = OllamaEmbeddingProvider.from_settings(settings)
    index_progress = IndexProgress()
    generation_provider = OllamaGenerationProvider.from_settings(settings)
    # Cloud providers with an API key first, then the local model (ADR-0007).
    generation_chain = build_chain(settings, generation_provider)
    model_gate = ModelGate()
    answer_progress = AnswerProgress()
    # One fetcher and one limiter per provider for requests and jobs (OSINT_DESIGN.md §4).
    fetcher = build_fetcher(settings)
    providers = build_providers(settings, fetcher)
    worker = Worker(
        session_factory,
        build_handlers(
            settings,
            blob_store,
            embedding_provider,
            index_progress,
            generation_chain,
            model_gate,
            answer_progress,
            fetcher=fetcher,
            collectors=providers.collectors(),
            discover=DiscoverSearchHandler(providers),
        ),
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
    app.state.embedding_provider = embedding_provider
    app.state.index_progress = index_progress
    app.state.generation_provider = generation_provider
    app.state.generation_chain = generation_chain
    app.state.model_gate = model_gate
    app.state.answer_progress = answer_progress
    app.state.providers = providers

    register_error_handlers(app)
    install_request_guards(app, settings.allowed_hosts)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(cases_router, prefix=API_PREFIX)
    app.include_router(sources_router, prefix=API_PREFIX)
    app.include_router(feeds_router, prefix=API_PREFIX)
    app.include_router(system.router, prefix=API_PREFIX)
    app.include_router(index_router, prefix=API_PREFIX)
    app.include_router(inquiries_router, prefix=API_PREFIX)
    app.include_router(discovery_router, prefix=API_PREFIX)
    return app
