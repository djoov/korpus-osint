"""Embedding provider interface (RAG_DESIGN.md §3). Implementations: `app.rag.ollama`."""

import math
from dataclasses import dataclass
from typing import Any, Protocol


class ModelError(Exception):
    """A failed embedding call. `transient` errors may succeed later (retry with backoff).

    Codes (RAG_DESIGN.md §5): `ollama_unavailable` (transient), `ollama_not_local`,
    `model_missing`, `model_not_embedding`, `input_too_long`, `ollama_rejected`,
    `dimension_mismatch`, `embedding_invalid`.
    """

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        transient: bool = False,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.transient = transient
        # A cloud provider's rate limit: when it may be asked again (`Retry-After`).
        self.retry_after_s = retry_after_s


@dataclass(frozen=True)
class ModelInfo:
    """The installed model as Ollama reports it, without loading it."""

    name: str  # installed name, e.g. "bge-m3:latest"
    digest: str  # pins the exact weights; stored with every embedding
    dimension: int | None  # from model metadata; responses are still checked
    context_length: int | None
    supports_embedding: bool | None  # None if the runtime does not report capabilities
    capabilities: tuple[str, ...] | None = None  # e.g. ("completion", "vision")


@dataclass(frozen=True)
class Embedding:
    vector: list[float]
    token_count: int  # exact, from the model's tokenizer


class EmbeddingProvider(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def describe(self) -> ModelInfo:
        """Look up the installed model. Raises ModelError."""
        ...

    def embed(self, text: str) -> Embedding:
        """Embed one text, never truncated. Raises ModelError."""
        ...


def check_vector(value: Any, dimension: int) -> list[float]:
    """The vector as a list of finite floats of exactly `dimension` elements."""
    if not isinstance(value, list):
        raise ModelError("embedding_invalid", "The embedding is not a list of numbers.")
    if len(value) != dimension:
        raise ModelError(
            "dimension_mismatch",
            f"The model returned {len(value)} dimensions; {dimension} are configured.",
        )
    vector: list[float] = []
    for number in value:
        # bool is an int subclass; JSON true/false is not a coordinate.
        if isinstance(number, bool) or not isinstance(number, int | float):
            raise ModelError("embedding_invalid", "The embedding contains a non-number.")
        if not math.isfinite(number):
            raise ModelError("embedding_invalid", "The embedding contains NaN or infinity.")
        vector.append(float(number))
    return vector
