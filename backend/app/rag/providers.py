"""Which model answers a question: the provider chain (ADR-0007).

Providers are tried in the order of `KORPUS_LLM_PROVIDERS` (default: Groq, Gemini, then
local Ollama). A cloud provider without an API key is left out. When a provider fails,
the next one answers the same question, and the failed one rests for a while so the
next questions do not wait for it again:

- `rate_limited`: as long as the provider's `Retry-After` says, else 60 s;
- `cloud_unavailable`: 30 s;
- `cloud_auth`, `model_missing`: 15 min (a configuration problem; fixing `.env` needs a
  restart anyway);
- `input_too_long` and invalid responses: no rest; they depend on the question.

The local provider never rests: it is the last resort, and when it fails the job is
retried by the worker (ADR-0006).
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings
from app.rag.cloud import CLOUD_PROVIDERS, CloudGenerationProvider
from app.rag.embeddings import ModelError, ModelInfo
from app.rag.ollama import Generation

REST_S = {
    "rate_limited": 60.0,
    "cloud_unavailable": 30.0,
    "cloud_auth": 900.0,
    "model_missing": 900.0,
}


class GenerationProvider(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def label(self) -> str: ...
    @property
    def model(self) -> str: ...

    local: bool
    num_ctx: int
    num_predict: int

    def describe(self) -> ModelInfo: ...

    def generate(
        self,
        system: str,
        user: str,
        *,
        num_predict: int,
        temperature: float = 0.1,
        on_text: Callable[[str, int], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
    ) -> Generation: ...


@dataclass(frozen=True)
class Rest:
    code: str
    seconds_left: float


class ProviderChain:
    def __init__(
        self, providers: list[GenerationProvider], clock: Callable[[], float] = time.monotonic
    ) -> None:
        if not providers:
            raise ValueError("At least one generation provider is needed.")
        self._providers = providers
        self._clock = clock
        self._lock = threading.Lock()
        self._resting: dict[str, tuple[float, str]] = {}  # name -> (until, code)

    @property
    def providers(self) -> list[GenerationProvider]:
        return list(self._providers)

    def available(self) -> list[GenerationProvider]:
        """Providers to try for the next question, in order."""
        now = self._clock()
        with self._lock:
            return [p for p in self._providers if self._resting.get(p.name, (0.0, ""))[0] <= now]

    def failed(self, provider: GenerationProvider, error: ModelError) -> None:
        if provider.local:
            return
        seconds = REST_S.get(error.code)
        if seconds is None:
            return
        if error.code == "rate_limited" and error.retry_after_s is not None:
            seconds = error.retry_after_s
        with self._lock:
            self._resting[provider.name] = (self._clock() + seconds, error.code)

    def rest(self, provider: GenerationProvider) -> Rest | None:
        now = self._clock()
        with self._lock:
            until, code = self._resting.get(provider.name, (0.0, ""))
        return Rest(code, until - now) if until > now else None


def build_chain(settings: Settings, local: GenerationProvider) -> ProviderChain:
    """The configured order, without cloud providers that have no API key."""
    providers: list[GenerationProvider] = []
    for name in settings.llm_provider_order:
        if name == "ollama":
            providers.append(local)
            continue
        key = getattr(settings, f"{name}_api_key")
        secret = key.get_secret_value().strip() if key is not None else ""
        if not secret:
            continue
        providers.append(
            CloudGenerationProvider(
                CLOUD_PROVIDERS[name],
                secret,
                getattr(settings, f"{name}_model"),
                num_ctx=getattr(settings, f"{name}_num_ctx"),
                num_predict=settings.cloud_num_predict,
                reasoning_effort=getattr(settings, f"{name}_reasoning_effort"),
                timeout_s=settings.cloud_timeout_s,
            )
        )
    if not providers:  # only keyless cloud providers listed: answer locally
        providers.append(local)
    return ProviderChain(providers)


def clouds_without_key(settings: Settings) -> list[str]:
    """Cloud providers listed but left out for want of a key, for the status page."""
    missing = []
    for name in settings.llm_provider_order:
        key = getattr(settings, f"{name}_api_key", None) if name != "ollama" else None
        if name != "ollama" and (key is None or not key.get_secret_value().strip()):
            missing.append(name)
    return missing
