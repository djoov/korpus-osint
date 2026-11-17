"""Ollama embedding adapter (RAG_DESIGN.md §3), against a mocked Ollama."""

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from app.core.config import Settings
from app.rag.embeddings import EmbeddingError
from app.rag.ollama import MAX_RESPONSE_BYTES, OllamaEmbeddingProvider, installed_name

URL = "http://127.0.0.1:11434"
DIGEST = "7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab"
DIM = 8

Handler = Callable[[httpx2.Request], httpx2.Response]


def ok_vector(dim: int = DIM) -> list[float]:
    return [1 / dim**0.5] * dim


def embed_reply(vectors: Any = None, tokens: Any = 7) -> httpx2.Response:
    body: dict[str, Any] = {"model": "bge-m3", "embeddings": vectors or [ok_vector()]}
    if tokens is not None:
        body["prompt_eval_count"] = tokens
    return httpx2.Response(200, json=body)


TAGS = {"models": [{"name": "bge-m3:latest", "model": "bge-m3:latest", "digest": DIGEST}]}
SHOW = {
    "model_info": {
        "general.architecture": "bert",
        "bert.embedding_length": DIM,
        "bert.context_length": 8192,
    },
    "capabilities": ["embedding"],
}


class FakeOllama:
    """Routes by path; records requests and their JSON bodies."""

    def __init__(self, **routes: Handler | httpx2.Response) -> None:
        defaults: dict[str, Handler | httpx2.Response] = {
            "/api/tags": httpx2.Response(200, json=TAGS),
            "/api/show": httpx2.Response(200, json=SHOW),
            "/api/embed": embed_reply(),
        }
        self.routes = defaults | {f"/api/{k}": v for k, v in routes.items()}
        self.requests: list[tuple[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.url.path, body))
        route = self.routes.get(request.url.path)
        if route is None:
            return httpx2.Response(404, text="404 page not found")
        return route(request) if callable(route) else route


def provider(
    ollama: FakeOllama, *, url: str = URL, allow_remote: bool = False
) -> OllamaEmbeddingProvider:
    settings = Settings(
        _env_file=None,
        db_password="unused",
        ollama_url=url,
        ollama_allow_remote=allow_remote,
        embedding_dimension=DIM,
    )
    return OllamaEmbeddingProvider.from_settings(settings, httpx2.MockTransport(ollama))


def error_of(call: Callable[[], object]) -> EmbeddingError:
    with pytest.raises(EmbeddingError) as info:
        call()
    return info.value


# --- embed ------------------------------------------------------------------------


def test_embed_sends_one_untruncated_input_and_returns_vector_and_tokens() -> None:
    ollama = FakeOllama()
    p = provider(ollama)

    result = p.embed("Anggaran banjir dipertanyakan.")

    assert result.vector == ok_vector()
    assert result.token_count == 7
    assert ollama.requests == [
        (
            "/api/embed",
            {"model": "bge-m3", "input": "Anggaran banjir dipertanyakan.", "truncate": False},
        )
    ]
    assert p.last_verified_dimension == DIM


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (embed_reply(vectors=[ok_vector(DIM - 1)]), "dimension_mismatch"),
        (embed_reply(vectors=[ok_vector(), ok_vector()]), "embedding_invalid"),
        (httpx2.Response(200, json={"model": "bge-m3", "embeddings": []}), "embedding_invalid"),
        (embed_reply(vectors=[[1.0] * (DIM - 1) + ["x"]]), "embedding_invalid"),
        (embed_reply(vectors=[[1.0] * (DIM - 1) + [True]]), "embedding_invalid"),
        (embed_reply(vectors=["not a list"]), "embedding_invalid"),
        (embed_reply(tokens=None), "embedding_invalid"),
        (embed_reply(tokens=0), "embedding_invalid"),
        (httpx2.Response(200, text="not json"), "embedding_invalid"),
        (httpx2.Response(200, json=[1, 2]), "embedding_invalid"),
    ],
)
def test_invalid_responses_are_rejected(reply: httpx2.Response, code: str) -> None:
    error = error_of(lambda: provider(FakeOllama(embed=reply)).embed("teks"))
    assert error.code == code
    assert error.transient is False


def test_nan_in_a_vector_is_rejected() -> None:
    # Python's json module accepts the non-standard NaN literal, so it must be checked.
    raw = '{"embeddings": [[NaN' + ", 0.1" * (DIM - 1) + ']], "prompt_eval_count": 3}'
    reply = httpx2.Response(200, content=raw.encode())
    error = error_of(lambda: provider(FakeOllama(embed=reply)).embed("teks"))
    assert error.code == "embedding_invalid"


@pytest.mark.parametrize(
    ("reply", "code", "transient"),
    [
        (httpx2.Response(404, json={"error": "model 'bge-m3' not found"}), "model_missing", False),
        (
            httpx2.Response(400, json={"error": "the input length exceeds the context length"}),
            "input_too_long",
            False,
        ),
        (
            httpx2.Response(501, json={"error": "This server does not support embeddings."}),
            "model_not_embedding",
            False,
        ),
        (httpx2.Response(500, json={"error": "out of memory"}), "ollama_unavailable", True),
        (httpx2.Response(503, text="busy"), "ollama_unavailable", True),
        (httpx2.Response(400, json={"error": "invalid request"}), "ollama_rejected", False),
        (httpx2.Response(404, text="404 page not found"), "ollama_rejected", False),
        (httpx2.Response(302, headers={"location": "http://elsewhere/"}), "ollama_rejected", False),
    ],
)
def test_error_statuses_map_to_codes(reply: httpx2.Response, code: str, transient: bool) -> None:
    error = error_of(lambda: provider(FakeOllama(embed=reply)).embed("teks"))
    assert (error.code, error.transient) == (code, transient)


def test_missing_model_names_the_pull_command() -> None:
    reply = httpx2.Response(404, json={"error": "model 'bge-m3' not found"})
    error = error_of(lambda: provider(FakeOllama(embed=reply)).embed("teks"))
    assert "ollama pull bge-m3" in error.detail


@pytest.mark.parametrize("exception", [httpx2.ConnectError("refused"), httpx2.ReadTimeout("slow")])
def test_unreachable_or_slow_ollama_is_transient(exception: Exception) -> None:
    def fail(_: httpx2.Request) -> httpx2.Response:
        raise exception

    error = error_of(lambda: provider(FakeOllama(embed=fail)).embed("teks"))
    assert (error.code, error.transient) == ("ollama_unavailable", True)


def test_oversized_response_is_rejected() -> None:
    reply = httpx2.Response(200, content=b" " * (MAX_RESPONSE_BYTES + 1))
    error = error_of(lambda: provider(FakeOllama(embed=reply)).embed("teks"))
    assert error.code == "embedding_invalid"


def test_empty_text_is_never_sent() -> None:
    ollama = FakeOllama()
    with pytest.raises(ValueError, match="empty"):
        provider(ollama).embed("  \n")
    assert ollama.requests == []


def test_embedding_calls_are_serialized_across_threads() -> None:
    active, peak = 0, 0
    lock = threading.Lock()

    def slow(_: httpx2.Request) -> httpx2.Response:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        return embed_reply()

    p = provider(FakeOllama(embed=slow))
    threads = [threading.Thread(target=p.embed, args=("teks",)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak == 1


# --- loopback rule ------------------------------------------------------------------


@pytest.mark.parametrize("url", ["http://192.168.1.20:11434", "https://ollama.example.org"])
def test_non_loopback_ollama_is_refused_before_connecting(url: str) -> None:
    ollama = FakeOllama()
    p = provider(ollama, url=url)

    for call in (lambda: p.embed("rahasia kasus"), p.describe):
        error = error_of(call)
        assert error.code == "ollama_not_local"
        assert "KORPUS_OLLAMA_ALLOW_REMOTE" in error.detail
    assert ollama.requests == []


def test_non_loopback_ollama_is_used_when_explicitly_allowed() -> None:
    ollama = FakeOllama()
    p = provider(ollama, url="http://192.168.1.20:11434", allow_remote=True)
    assert p.embed("teks").token_count == 7


@pytest.mark.parametrize(
    "url", ["http://localhost:11434", "http://[::1]:11434", "http://127.0.0.2"]
)
def test_loopback_variants_are_local(url: str) -> None:
    assert provider(FakeOllama(), url=url).embed("teks").token_count == 7


# --- describe -----------------------------------------------------------------------


def test_describe_reports_installed_model_digest_and_metadata() -> None:
    ollama = FakeOllama()
    info = provider(ollama).describe()

    assert info.name == "bge-m3:latest"
    assert info.digest == DIGEST
    assert (info.dimension, info.context_length, info.supports_embedding) == (DIM, 8192, True)
    assert ollama.requests[1] == ("/api/show", {"model": "bge-m3:latest"})
    assert all(path != "/api/embed" for path, _ in ollama.requests)  # model not loaded


def test_describe_reports_a_missing_model() -> None:
    ollama = FakeOllama(tags=httpx2.Response(200, json={"models": [{"name": "gemma3:4b"}]}))
    error = error_of(provider(ollama).describe)
    assert error.code == "model_missing"


def test_describe_tolerates_missing_metadata() -> None:
    ollama = FakeOllama(show=httpx2.Response(200, json={}))
    info = provider(ollama).describe()
    assert (info.dimension, info.context_length, info.supports_embedding) == (None, None, None)


def test_describe_requires_a_digest() -> None:
    tags = {"models": [{"name": "bge-m3:latest"}]}
    ollama = FakeOllama(tags=httpx2.Response(200, json=tags))
    assert error_of(provider(ollama).describe).code == "ollama_rejected"


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ("bge-m3", "bge-m3:latest"),
        ("bge-m3:latest", "bge-m3:latest"),
        ("bge-m3:567m", "bge-m3:567m"),
        ("registry.example.org:5000/team/bge-m3", "registry.example.org:5000/team/bge-m3:latest"),
    ],
)
def test_installed_name(configured: str, expected: str) -> None:
    assert installed_name(configured) == expected
