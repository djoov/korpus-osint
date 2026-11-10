"""Engine and per-request session handling."""

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings


def build_engine(settings: Settings) -> Engine:
    # create_engine does not connect; the first query does.
    return create_engine(
        settings.database_url(),
        pool_pre_ping=True,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_s,
            # Timestamps come back in UTC regardless of the server's default.
            "options": "-c timezone=UTC",
        },
    )


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency: one session per request, rolled back if the handler fails."""
    factory: sessionmaker[Session] = request.app.state.session_factory
    with factory() as session:
        yield session
