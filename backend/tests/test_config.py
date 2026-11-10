from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_defaults_bind_to_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("KORPUS_ENV", "KORPUS_LOG_LEVEL", "KORPUS_HOST", "KORPUS_PORT"):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.env == "development"
    assert settings.log_level == "INFO"
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000


def test_reads_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KORPUS_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("KORPUS_PORT", "9001")

    settings = Settings(_env_file=None)

    assert settings.log_level == "DEBUG"
    assert settings.port == 9001


def test_reads_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("KORPUS_ENV=production\n", encoding="utf-8")

    assert Settings(_env_file=env_file).env == "production"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("KORPUS_LOG_LEVEL", "VERBOSE"),
        ("KORPUS_ENV", "staging"),
        ("KORPUS_PORT", "0"),
        ("KORPUS_PORT", "70000"),
        ("KORPUS_PORT", "abc"),
    ],
)
def test_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
