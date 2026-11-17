from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import ENV_FILE, Settings

_VARS = (
    "KORPUS_ENV",
    "KORPUS_LOG_LEVEL",
    "KORPUS_HOST",
    "KORPUS_PORT",
    "KORPUS_ALLOW_REMOTE",
    "KORPUS_DB_HOST",
    "KORPUS_DB_PORT",
    "KORPUS_DB_USER",
    "KORPUS_DB_PASSWORD",
    "KORPUS_DB_NAME",
    "KORPUS_OLLAMA_URL",
    "KORPUS_OLLAMA_ALLOW_REMOTE",
    "KORPUS_EMBEDDING_MODEL",
    "KORPUS_EMBEDDING_DIMENSION",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _VARS:
        monkeypatch.delenv(name, raising=False)


def test_env_file_is_repository_root() -> None:
    assert ENV_FILE.name == ".env"
    assert (ENV_FILE.parent / "compose.yaml").is_file()


def test_defaults_bind_to_loopback() -> None:
    settings = Settings(_env_file=None, db_password="pw")

    assert settings.env == "development"
    assert settings.log_level == "INFO"
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.allow_remote is False
    assert settings.allowed_hosts == ["127.0.0.1", "localhost", "::1"]
    assert (settings.db_host, settings.db_port, settings.db_name) == ("127.0.0.1", 5433, "korpus")


def test_database_password_is_required() -> None:
    with pytest.raises(ValidationError, match="db_password"):
        Settings(_env_file=None)


def test_database_url_never_shows_password_by_default() -> None:
    settings = Settings(_env_file=None, db_password="s3cret-value")

    url = settings.database_url()
    assert str(url) == "postgresql+psycopg://korpus:***@127.0.0.1:5433/korpus"
    assert "s3cret-value" not in repr(settings)
    assert url.password == "s3cret-value"
    assert settings.database_url("other").database == "other"
    assert settings.test_db_name == "korpus_test"


def test_reads_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KORPUS_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("KORPUS_PORT", "9001")
    monkeypatch.setenv("KORPUS_DB_PASSWORD", "from-env")

    settings = Settings(_env_file=None)

    assert settings.log_level == "DEBUG"
    assert settings.port == 9001
    assert settings.db_password.get_secret_value() == "from-env"


def test_reads_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("KORPUS_ENV=production\nKORPUS_DB_PASSWORD=x\n", encoding="utf-8")

    assert Settings(_env_file=env_file).env == "production"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("KORPUS_LOG_LEVEL", "VERBOSE"),
        ("KORPUS_ENV", "staging"),
        ("KORPUS_PORT", "0"),
        ("KORPUS_PORT", "70000"),
        ("KORPUS_PORT", "abc"),
        ("KORPUS_DB_PORT", "0"),
        ("KORPUS_DB_NAME", 'korpus"; DROP DATABASE x; --'),
        ("KORPUS_DB_NAME", "1starts_with_digit"),
    ],
)
def test_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_password="pw")


def test_ingestion_defaults() -> None:
    settings = Settings(_env_file=None, db_password="pw")

    assert settings.storage_dir == ENV_FILE.parent / "data" / "storage"
    assert settings.worker_threads == 2


def test_relative_storage_dir_starts_at_repository_root(tmp_path: Path) -> None:
    relative = Settings(_env_file=None, db_password="pw", storage_dir="custom/blobs")
    absolute = Settings(_env_file=None, db_password="pw", storage_dir=tmp_path)

    assert relative.storage_dir == ENV_FILE.parent / "custom" / "blobs"
    assert absolute.storage_dir == tmp_path


@pytest.mark.parametrize("threads", ["-1", "9"])
def test_worker_threads_are_bounded(monkeypatch: pytest.MonkeyPatch, threads: str) -> None:
    monkeypatch.setenv("KORPUS_WORKER_THREADS", threads)

    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_password="pw")


def test_ollama_defaults_are_local_bge_m3() -> None:
    settings = Settings(_env_file=None, db_password="pw")

    assert settings.ollama_url == "http://127.0.0.1:11434"
    assert settings.ollama_is_local is True
    assert settings.ollama_allow_remote is False
    assert (settings.embedding_model, settings.embedding_dimension) == ("bge-m3", 1024)


@pytest.mark.parametrize(
    ("url", "normalized", "local"),
    [
        ("http://localhost:11434/", "http://localhost:11434", True),
        ("http://[::1]:11434", "http://[::1]:11434", True),
        (" https://ollama.example.org ", "https://ollama.example.org", False),
        ("http://10.0.0.5:11434", "http://10.0.0.5:11434", False),
    ],
)
def test_ollama_url_is_normalized(url: str, normalized: str, local: bool) -> None:
    settings = Settings(_env_file=None, db_password="pw", ollama_url=url)
    assert (settings.ollama_url, settings.ollama_is_local) == (normalized, local)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://127.0.0.1",
        "127.0.0.1:11434",
        "http://user:pw@127.0.0.1:11434",
        "http://127.0.0.1:11434/api",
        "http://127.0.0.1:11434?x=1",
        "http://127.0.0.1:99999",
        "http://",
    ],
)
def test_invalid_ollama_urls_are_refused(url: str) -> None:
    with pytest.raises(ValidationError, match="ollama_url"):
        Settings(_env_file=None, db_password="pw", ollama_url=url)
