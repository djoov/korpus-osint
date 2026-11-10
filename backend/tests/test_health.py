from fastapi.testclient import TestClient

from app import __version__


def test_health_returns_ok(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "korpus-backend",
        "version": __version__,
    }


def test_health_is_only_served_under_api_prefix(client: TestClient) -> None:
    assert client.get("/health").status_code == 404


def test_health_rejects_other_methods(client: TestClient) -> None:
    response = client.post("/api/health", headers={"X-Korpus-Client": "test"})

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"
    assert response.headers["allow"] == "GET"
