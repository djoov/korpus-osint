"""Application settings loaded from environment variables and an optional `.env` file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/.env, independent of the current working directory.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    """Runtime configuration. Every field maps to a `KORPUS_*` environment variable."""

    model_config = SettingsConfigDict(
        env_prefix="KORPUS_",
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Environment = "development"
    log_level: LogLevel = "INFO"
    # Loopback by default: there is no authentication yet, so the API must not be
    # reachable from other machines unless someone opts in explicitly.
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)


@lru_cache
def get_settings() -> Settings:
    return Settings()
