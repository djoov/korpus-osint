"""GET /api/system/embedding (RAG_DESIGN.md §6), with a mocked Ollama."""

import httpx2
from fastapi.testclient import TestClient

from app.rag.ollama import OllamaEmbeddingProvider
from tests.test_ollama import DIGEST, SHOW, FakeOllama

URL = "/api/system/embedding"


def use_ollama(client: TestClient, ollama: FakeOllama, *, dimension: int = 1024) -> None:
    client.app.state.embedding_provider = OllamaEmbeddingProvider(  # type: ignore[attr-defined]
        "http://127.0.0.1:11434",
        "bge-m3",
        dimension,
        allow_remote=False,
        is_local=True,
        transport=httpx2.MockTransport(ollama),
    )


def show(dimension: int = 1024, capabilities: list[str] | None = None) -> httpx2.Response:
    body = {
        "model_info": SHOW["model_info"] | {"bert.embedding_length": dimension},
        "capabilities": capabilities if capabilities is not None else ["embedding"],
    }
    return httpx2.Response(200, json=body)


def codes(body: dict) -> list[str]:
    return [p["code"] for p in body["problems"]]


def test_ready_when_ollama_model_and_column_agree(db_client: TestClient) -> None:
    ollama = FakeOllama(show=show())
    use_ollama(db_client, ollama)

    response = db_client.get(URL)

    assert response.status_code == 200
    assert response.json() == {
        "ready": True,
        "ollama_url": "http://127.0.0.1:11434",
        "model": "bge-m3",
        "installed_name": "bge-m3:latest",
        "model_digest": DIGEST,
        "configured_dimension": 1024,
        "model_dimension": 1024,
        "column_dimension": 1024,
        "last_verified_dimension": None,
        "problems": [],
    }
    assert all(path != "/api/embed" for path, _ in ollama.requests)  # does not load the model


def test_ollama_down_is_reported_not_raised(db_client: TestClient) -> None:
    def refuse(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    use_ollama(db_client, FakeOllama(tags=refuse))
    body = db_client.get(URL).json()

    assert body["ready"] is False
    assert codes(body) == ["ollama_unavailable"]
    assert body["column_dimension"] == 1024
    assert body["model_digest"] is None


def test_missing_model_is_reported(db_client: TestClient) -> None:
    use_ollama(db_client, FakeOllama(tags=httpx2.Response(200, json={"models": []})))
    body = db_client.get(URL).json()
    assert codes(body) == ["model_missing"]
    assert "ollama pull bge-m3" in body["problems"][0]["message"]


def test_dimension_mismatch_with_model_and_column(db_client: TestClient) -> None:
    use_ollama(db_client, FakeOllama(show=show(768)), dimension=768)
    body = db_client.get(URL).json()
    # The model makes 768 as configured, but the database column holds 1024.
    assert codes(body) == ["dimension_mismatch"]
    assert "1024" in body["problems"][0]["message"]

    use_ollama(db_client, FakeOllama(show=show(768)))
    assert codes(db_client.get(URL).json()) == ["dimension_mismatch"]


def test_generation_model_configured_for_embeddings(db_client: TestClient) -> None:
    use_ollama(db_client, FakeOllama(show=show(capabilities=["completion", "vision"])))
    assert codes(db_client.get(URL).json()) == ["model_not_embedding"]
