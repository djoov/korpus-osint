"""Alembic environment.

Connection source, in order:
1. `config.attributes["connection"]`: an open connection passed in by tests.
2. The database configured in settings (root .env).
"""

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import Connection

import app.db.models  # noqa: F401  (registers all tables on Base.metadata)
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.base import Base

config = context.config
target_metadata = Base.metadata


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_offline() -> None:
    """`alembic upgrade head --sql`: print SQL instead of executing it."""
    context.configure(
        url=get_settings().database_url().render_as_string(hide_password=True),
        target_metadata=target_metadata,
        literal_binds=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    settings = get_settings()
    configure_logging(settings.log_level)
    engine = create_engine(settings.database_url(), poolclass=pool.NullPool)
    with engine.connect() as conn:
        _run(conn)


if context.is_offline_mode():
    run_offline()
else:
    run_online()
