"""ADR-0003 request guards and bind-address policy."""

import pytest
from fastapi.testclient import TestClient

from app.__main__ import check_bind_address
from app.core.config import Settings
from app.core.security import CLIENT_HEADER, host_without_port
from app.main import create_app


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("127.0.0.1:8000", "127.0.0.1"),
        ("LOCALHOST:5173", "localhost"),
        ("localhost", "localhost"),
        ("[::1]:8000", "::1"),
        ("evil.example:80", "evil.example"),
        ("", ""),
    ],
)
def test_host_without_port(header: str, expected: str) -> None:
    assert host_without_port(header) == expected


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:5173", "[::1]:8000"])
def test_loopback_hosts_are_accepted(client: TestClient, host: str) -> None:
    assert client.get("/api/health", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "rebind.attacker.test:8000", "192.168.1.5"])
def test_foreign_host_header_is_rejected(client: TestClient, host: str) -> None:
    response = client.get("/api/health", headers={"Host": host})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_host"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_state_changing_request_without_client_header_is_rejected(
    client: TestClient, method: str
) -> None:
    response = client.request(method, "/api/cases", json={"title": "x"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "client_header_missing"


def test_safe_methods_do_not_need_client_header(client: TestClient) -> None:
    assert client.get("/api/health").status_code == 200


def test_cross_origin_preflight_gets_no_cors_headers(client: TestClient) -> None:
    response = client.options(
        "/api/cases",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": CLIENT_HEADER,
        },
    )

    assert "access-control-allow-origin" not in response.headers


def test_unknown_route_uses_error_format(client: TestClient) -> None:
    response = client.get("/api/nope")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not Found"}}


def test_database_down_returns_503(settings: Settings) -> None:
    # Port 1 on loopback refuses connections immediately.
    down = settings.model_copy(update={"db_port": 1, "db_connect_timeout_s": 1})
    with TestClient(create_app(down), base_url="http://127.0.0.1") as c:
        response = c.get("/api/cases")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"


# --- bind address -----------------------------------------------------------------


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, db_password="unused", **overrides)  # type: ignore[arg-type]


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "127.0.0.2"])
def test_loopback_bind_is_allowed(host: str) -> None:
    assert check_bind_address(_settings(host=host)) is None


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "myhost"])  # noqa: S104
def test_non_loopback_bind_is_refused_by_default(host: str) -> None:
    error = check_bind_address(_settings(host=host))

    assert error is not None
    assert "KORPUS_ALLOW_REMOTE" in error


def test_non_loopback_bind_with_explicit_override() -> None:
    settings = _settings(host="0.0.0.0", allow_remote=True)  # noqa: S104

    assert check_bind_address(settings) is None
    assert "0.0.0.0" in settings.allowed_hosts  # noqa: S104
