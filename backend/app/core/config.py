"""Application settings loaded from environment variables and the repository-root `.env`."""

import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

# Repository-root .env, shared with Docker Compose (ADR-0004).
REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
Environment = Literal["development", "test", "production"]

LOOPBACK_HOSTNAMES = ("127.0.0.1", "localhost", "::1")
# A URL or an e-mail address, without spaces or the characters that would break the
# User-Agent's comment syntax.
_CONTACT = re.compile(r"https?://[^\s()<>;\\]+|[^\s()<>;\\@]+@[^\s()<>;\\@]+\.[^\s()<>;\\@]+")


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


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
    # Loopback by default: there is no authentication (ADR-0003).
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    # Binding to a non-loopback address is refused unless this is set explicitly.
    allow_remote: bool = False

    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5433, ge=1, le=65535)
    db_user: str = "korpus"
    db_password: SecretStr
    db_name: str = Field(default="korpus", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    db_connect_timeout_s: int = Field(default=5, ge=1, le=60)

    # Original bytes of uploads and captures (ADR-0005).
    storage_dir: Path = REPO_ROOT / "data" / "storage"
    # Background job worker (ADR-0006). 0 disables it (tests process jobs explicitly).
    worker_threads: int = Field(default=2, ge=0, le=8)
    worker_poll_interval_s: float = Field(default=1.0, gt=0, le=60)

    # Server-side fetching (FETCH_POLICY.md §4).
    fetch_connect_timeout_s: float = Field(default=5.0, gt=0, le=60)
    fetch_read_timeout_s: float = Field(default=15.0, gt=0, le=120)
    fetch_total_timeout_s: float = Field(default=30.0, gt=0, le=300)
    fetch_max_html_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    fetch_max_pdf_bytes: int = Field(default=25 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    fetch_max_feed_bytes: int = Field(default=5 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    # Feeds are polled on demand; each poll takes at most this many of the newest entries.
    feed_max_entries_per_poll: int = Field(default=50, ge=1, le=500)
    # Appended to the User-Agent when set (OSINT_DESIGN.md §11 Q3): a URL or e-mail address
    # where whoever runs this Korpus can be reached. Wikimedia asks automated clients for
    # one. Empty by default: the User-Agent then names only Korpus.
    contact: str = Field(default="", max_length=200)

    # Discovery providers (OSINT_DESIGN.md §4): at most one request in flight per
    # provider, at least this far apart.
    wikidata_min_interval_s: float = Field(default=1.0, ge=0.2, le=60)
    rdap_min_interval_s: float = Field(default=1.0, ge=0.2, le=60)
    # GDELT: gap after a successful request; a 429 pauses it for 5 minutes (§1.4).
    gdelt_min_interval_s: float = Field(default=10.0, ge=5.0, le=3600)
    # A lookup inside an API request waits at most this long for its turn.
    discovery_max_wait_s: float = Field(default=10.0, gt=0, le=120)

    # Uploads (FETCH_POLICY.md §5) and parsing.
    upload_max_pdf_bytes: int = Field(default=25 * 1024 * 1024, ge=1024, le=200 * 1024 * 1024)
    upload_max_text_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    parse_max_pdf_pages: int = Field(default=2000, ge=1, le=100_000)

    # Embeddings through a local Ollama (RAG_DESIGN.md §3). Case text is sent to this URL,
    # so a non-loopback address is refused unless explicitly allowed.
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_allow_remote: bool = False
    ollama_timeout_s: float = Field(default=180.0, gt=0, le=1800)
    embedding_model: str = Field(default="bge-m3", min_length=1, pattern=r"^[\w.:/-]+$")
    embedding_dimension: int = Field(default=1024, ge=1, le=16_000)

    # Answer generation and retrieval (RAG_DESIGN.md §10-13).
    llm_model: str = Field(default="gemma3:4b", min_length=1, pattern=r"^[\w.:/-]+$")
    llm_timeout_s: float = Field(default=600.0, gt=0, le=3600)
    llm_num_ctx: int = Field(default=8192, ge=2048, le=131_072)
    llm_num_predict: int = Field(default=700, ge=64, le=4096)
    retrieval_top_k: int = Field(default=8, ge=1, le=50)
    retrieval_per_source: int = Field(default=4, ge=1, le=50)
    retrieval_min_score: float = Field(default=0.45, ge=-1.0, le=1.0)
    # Only excerpts within this distance of the best score go to the model (§10).
    retrieval_relative_window: float = Field(default=0.08, ge=0.0, le=2.0)
    # A cited sentence must reach this similarity to a cited excerpt (§12).
    support_min_score: float = Field(default=0.6, ge=-1.0, le=1.0)

    # Which model answers, in order of preference (ADR-0007). A cloud provider without an
    # API key is skipped; a failing one is skipped for a while. The question and the
    # excerpts given to the model are sent to the cloud provider that answers.
    # `ollama` alone keeps everything on this machine.
    llm_providers: str = "groq,gemini,ollama"
    groq_api_key: SecretStr | None = None
    groq_model: str = Field(default="openai/gpt-oss-120b", min_length=1, pattern=r"^[\w.:/-]+$")
    # Prompt + answer budget. Groq's free tier allows about 8,000 tokens per minute.
    groq_num_ctx: int = Field(default=8000, ge=2048, le=1_000_000)
    groq_reasoning_effort: Literal["", "low", "medium", "high"] = "low"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(
        default="gemini-flash-lite-latest", min_length=1, pattern=r"^[\w.:/-]+$"
    )
    gemini_num_ctx: int = Field(default=32_768, ge=2048, le=1_000_000)
    gemini_reasoning_effort: Literal["", "none", "low", "medium", "high"] = ""
    # Cloud models may reason before answering; their thinking counts toward this limit.
    cloud_num_predict: int = Field(default=2048, ge=64, le=32_768)
    cloud_timeout_s: float = Field(default=120.0, gt=0, le=1800)

    @field_validator("llm_providers")
    @classmethod
    def _check_providers(cls, value: str) -> str:
        names = [n.strip().lower() for n in value.split(",") if n.strip()]
        unknown = sorted(set(names) - {"groq", "gemini", "ollama"})
        if not names or unknown or len(set(names)) != len(names):
            raise ValueError(
                "llm_providers must list groq, gemini, and/or ollama, each at most once"
            )
        return ",".join(names)

    @field_validator("contact")
    @classmethod
    def _check_contact(cls, value: str) -> str:
        value = value.strip()
        if value and not _CONTACT.fullmatch(value):
            raise ValueError("contact must be an http(s) URL or an e-mail address")
        return value

    @property
    def llm_provider_order(self) -> list[str]:
        return self.llm_providers.split(",")

    @field_validator("ollama_url")
    @classmethod
    def _plain_http_base_url(cls, value: str) -> str:
        """Scheme, host, and optional port only: no credentials, path, query, or fragment."""
        parts = urlsplit(value.strip())
        try:
            parts.port  # noqa: B018  (raises ValueError for an invalid port)
        except ValueError as exc:
            raise ValueError("ollama_url has an invalid port") from exc
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("ollama_url must be an http(s) URL with a host")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("ollama_url must not contain credentials, a query, or a fragment")
        if parts.path not in ("", "/"):
            raise ValueError("ollama_url must not contain a path")
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def ollama_is_local(self) -> bool:
        return is_loopback(urlsplit(self.ollama_url).hostname or "")

    @field_validator("storage_dir")
    @classmethod
    def _storage_dir_from_repo_root(cls, value: Path) -> Path:
        """Relative paths are relative to the repository root, not the working directory."""
        return value if value.is_absolute() else REPO_ROOT / value

    @property
    def allowed_hosts(self) -> list[str]:
        """Accepted `Host` header names (DNS-rebinding defence, ADR-0003)."""
        hosts = list(LOOPBACK_HOSTNAMES)
        if self.allow_remote and self.host not in hosts:
            hosts.append(self.host)
        return hosts

    def database_url(self, database: str | None = None) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=database or self.db_name,
        )

    @property
    def test_db_name(self) -> str:
        return f"{self.db_name}_test"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required fields come from the environment
