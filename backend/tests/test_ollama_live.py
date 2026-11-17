"""Against the real local Ollama with bge-m3 (RAG_DESIGN.md §7). Skipped when Ollama or
the model is not available, so the suite runs without them."""

import math
import re

import httpx2
import pytest

from app.core.config import Settings
from app.rag.embeddings import EmbeddingError
from app.rag.ollama import OllamaEmbeddingProvider


@pytest.fixture(scope="module")
def live() -> OllamaEmbeddingProvider:
    settings = Settings(_env_file=None, db_password="unused")
    try:
        tags = httpx2.get(f"{settings.ollama_url}/api/tags", timeout=2.0, trust_env=False)
        names = {m["name"] for m in tags.json()["models"]}
    except (httpx2.HTTPError, ValueError, KeyError) as exc:
        pytest.skip(f"Ollama not reachable at {settings.ollama_url}: {type(exc).__name__}")
    if "bge-m3:latest" not in names:
        pytest.skip("bge-m3 is not installed (ollama pull bge-m3)")
    return OllamaEmbeddingProvider.from_settings(settings)


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_describe_reports_the_spike_results(live: OllamaEmbeddingProvider) -> None:
    info = live.describe()
    assert info.name == "bge-m3:latest"
    assert re.fullmatch(r"[0-9a-f]{64}", info.digest)
    assert (info.dimension, info.supports_embedding) == (1024, True)


def test_real_embeddings_are_unit_vectors_and_cross_lingual(
    live: OllamaEmbeddingProvider,
) -> None:
    indonesian = live.embed("Dana penanggulangan banjir tahun 2025 menjadi sorotan.")
    english = live.embed("The 2025 flood relief budget came under scrutiny.")
    unrelated = live.embed("Resep nasi goreng dengan telur dan kecap manis.")

    assert len(indonesian.vector) == 1024
    assert indonesian.token_count > 0
    assert math.isclose(math.sqrt(cosine(indonesian.vector, indonesian.vector)), 1.0, abs_tol=1e-3)
    assert cosine(indonesian.vector, english.vector) > cosine(indonesian.vector, unrelated.vector)
    assert live.last_verified_dimension == 1024


def test_over_long_input_is_refused_not_truncated(live: OllamaEmbeddingProvider) -> None:
    with pytest.raises(EmbeddingError) as info:
        live.embed("kata " * 12_000)
    assert info.value.code == "input_too_long"
