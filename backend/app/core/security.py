"""Request guards for the local-only MVP (ADR-0003).

1. Host check: reject requests whose Host header is not an allowed name. Defends
   against DNS rebinding, where a malicious page resolves its own domain to 127.0.0.1.
2. CSRF header: state-changing methods must carry `X-Korpus-Client`. A browser cannot
   add a custom header to a cross-origin request without a CORS preflight, and the API
   never answers preflights with CORS headers.
"""

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

from app.api.errors import error_response

CLIENT_HEADER = "X-Korpus-Client"
STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def host_without_port(host_header: str) -> str:
    host = host_header.strip().lower()
    if host.startswith("["):  # IPv6 literal, e.g. "[::1]:8000"
        return host[1 : host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def install_request_guards(app: FastAPI, allowed_hosts: list[str]) -> None:
    allowed = frozenset(h.lower() for h in allowed_hosts)

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if host_without_port(request.headers.get("host", "")) not in allowed:
            return error_response(400, "invalid_host", "Host header is not allowed.")
        if request.method in STATE_CHANGING_METHODS and not request.headers.get(CLIENT_HEADER):
            return error_response(
                403, "client_header_missing", f"State-changing requests need {CLIENT_HEADER}."
            )
        return await call_next(request)
