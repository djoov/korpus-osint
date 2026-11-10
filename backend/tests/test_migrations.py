"""Migrations must round-trip and match the ORM models."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect

from app.db.base import Base
from tests.conftest import run_migrations


def test_models_match_migrations(db_engine: Engine) -> None:
    with db_engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)

    assert diff == []


def test_downgrade_to_base_and_upgrade_again(db_engine: Engine) -> None:
    run_migrations(db_engine, "base", downgrade=True)
    assert "investigation_case" not in inspect(db_engine).get_table_names()

    run_migrations(db_engine)
    assert "investigation_case" in inspect(db_engine).get_table_names()
