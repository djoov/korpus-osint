import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import CLIENT_HEADER
from app.db.base import Base
from app.main import create_app
from app.storage.blobs import LocalBlobStore

BACKEND_DIR = Path(__file__).resolve().parents[1]
BASE_URL = "http://127.0.0.1"  # an allowed Host (ADR-0003)
_LOGGER_NAMES = ("", "uvicorn", "uvicorn.error", "uvicorn.access")


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    """configure_logging() mutates global loggers; put them back after each test."""
    saved = {
        name: (
            logging.getLogger(name).handlers[:],
            logging.getLogger(name).level,
            logging.getLogger(name).propagate,
        )
        for name in _LOGGER_NAMES
    }
    yield
    for name, (handlers, level, propagate) in saved.items():
        logger = logging.getLogger(name)
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate


# --- Tests without a database ---------------------------------------------------


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    # Ignore the developer's .env so these tests are reproducible. The app never
    # connects unless a route queries the database. No worker threads in tests.
    return Settings(
        _env_file=None,
        env="test",
        db_password="unused",
        worker_threads=0,
        storage_dir=tmp_path / "storage",
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings), base_url=BASE_URL) as c:
        yield c


# --- Tests with the PostgreSQL test database --------------------------------------


@pytest.fixture(scope="session")
def db_settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """Real connection settings from .env, pointed at the <db_name>_test database."""
    try:
        base = Settings(env="test", log_level="WARNING")
    except ValidationError:
        pytest.fail(
            "KORPUS_DB_PASSWORD is not set. Copy .env.example to .env (docs/DEVELOPMENT.md)."
        )
    return base.model_copy(
        update={
            "db_name": base.test_db_name,
            "worker_threads": 0,
            "storage_dir": tmp_path_factory.mktemp("storage"),
            # Never call a real cloud model from tests (ADR-0007), whatever .env holds.
            "groq_api_key": None,
            "gemini_api_key": None,
        }
    )


def _ensure_test_database(settings: Settings) -> None:
    main_db = settings.db_name.removesuffix("_test")
    admin = create_engine(settings.database_url(main_db), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": settings.db_name}
            )
            if not exists:
                # db_name is validated as a plain identifier in Settings.
                conn.execute(text(f'CREATE DATABASE "{settings.db_name}"'))
    except OperationalError:
        pytest.fail(
            f"PostgreSQL is not reachable at {settings.db_host}:{settings.db_port}. "
            "Start it with: docker compose up -d --wait"
        )
    finally:
        admin.dispose()


def run_migrations(engine: Engine, revision: str = "head", downgrade: bool = False) -> None:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        if downgrade:
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)


@pytest.fixture(scope="session")
def db_engine(db_settings: Settings) -> Iterator[Engine]:
    assert db_settings.db_name.endswith("_test"), "refusing to reset a non-test database"
    _ensure_test_database(db_settings)
    engine = create_engine(db_settings.database_url())
    with engine.begin() as conn:  # start every run from an empty schema
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    run_migrations(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def clean_db(db_engine: Engine) -> Iterator[Engine]:
    """The test database engine; all tables are emptied after the test."""
    yield db_engine
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture
def session_factory(clean_db: Engine) -> sessionmaker[Session]:
    return sessionmaker(clean_db, expire_on_commit=False)


@pytest.fixture
def db_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def blobs(db_settings: Settings) -> LocalBlobStore:
    return LocalBlobStore(db_settings.storage_dir)


@pytest.fixture
def db_client(db_settings: Settings, clean_db: Engine) -> Iterator[TestClient]:
    """Client against the test database, with the client header set. Tables are emptied after."""
    app = create_app(db_settings)
    with TestClient(app, base_url=BASE_URL, headers={CLIENT_HEADER: "test"}) as c:
        yield c
