"""SSRF-safe HTTP fetcher (FETCH_POLICY.md).

Defences, in the order a request meets them:
1. `validate_url` on the submitted URL and on every redirect target (§1, §3).
2. robots.txt (§7) and per-host politeness, unless disabled for the robots fetch itself.
   `api` fetches to a documented API endpoint (`apis.py`, §7.1) skip robots.txt only.
3. `GuardedBackend`: resolves the host and refuses to open the socket if ANY resolved
   address is not public (§2). Checking at connect time closes DNS rebinding.
4. Streaming body with a decoded-size limit and a total deadline (§4).
5. Content sniffing against the allowed types for the purpose (§5).
No proxy, no cookies, no credentials (§6).
"""

import http.cookiejar
import logging
import socket
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from email.utils import parsedate_to_datetime
from typing import Literal, Protocol
from urllib.parse import urljoin

import httpcore2
import httpx2

from app import __version__
from app.ingestion.apis import is_documented_api
from app.ingestion.urls import UrlNotAllowed, host_of, is_public_ip, validate_url
from app.jobs.queue import JobError

logger = logging.getLogger("korpus.fetch")

USER_AGENT = f"Korpus/{__version__} (local investigative research tool)"
ROBOTS_AGENT = "Korpus"


def user_agent(contact: str = "") -> str:
    """The User-Agent, with the operator's contact appended when configured (§6).
    Wikimedia asks automated clients for one; `KORPUS_CONTACT` is empty by default."""
    if not contact:
        return USER_AGENT
    return f"Korpus/{__version__} (local investigative research tool; {contact})"


# `api`: JSON from a discovery provider's API (OSINT_DESIGN.md §4). `api_text`: the same,
# for a provider that reports errors as a text or HTML page with status 200 (GDELT); the
# adapter reads such a body as text and never parses it as HTML.
Purpose = Literal["page", "feed", "robots", "api", "api_text"]

HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
FEED_TYPES = frozenset(
    {"application/rss+xml", "application/atom+xml", "application/xml", "text/xml"}
)
PDF = "application/pdf"
TEXT = "text/plain"
JSON_TYPES = frozenset({"application/json", "application/rdap+json"})

Resolver = Callable[[str, int], list[str]]


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


class AddressBlocked(Exception):
    """The host resolved to a non-public address. Never retried."""


# --- connect-time guard ----------------------------------------------------------


class GuardedBackend(httpcore2.NetworkBackend):
    """Resolves, validates every address, then connects to a validated address.

    `allow_private` exists for tests that talk to a local server; production code never
    sets it.
    """

    def __init__(
        self,
        resolver: Resolver = system_resolver,
        *,
        allow_private: frozenset[str] = frozenset(),
    ) -> None:
        self._inner = httpcore2.SyncBackend()
        self._resolve = resolver
        self._allow_private = allow_private

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[httpcore2.SOCKET_OPTION] | None = None,
    ) -> httpcore2.NetworkStream:
        try:
            addresses = self._resolve(host, port)
        except OSError as exc:
            raise httpcore2.ConnectError(f"DNS lookup failed: {exc}") from exc
        if not addresses:
            raise httpcore2.ConnectError("DNS lookup returned no addresses")
        blocked = [a for a in addresses if not (is_public_ip(a) or a in self._allow_private)]
        if blocked:
            logger.warning("address blocked", extra={"host": host.lower(), "blocked": len(blocked)})
            raise AddressBlocked(host)
        last: Exception | None = None
        for address in addresses:
            try:
                return self._inner.connect_tcp(
                    address, port, timeout, local_address, socket_options
                )
            except httpcore2.ConnectError as exc:
                last = exc
        raise last or httpcore2.ConnectError("could not connect")

    def connect_unix_socket(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN201
        raise AddressBlocked("unix sockets are not allowed")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


class GuardedTransport(httpx2.HTTPTransport):
    """httpx2 transport whose connection pool uses `GuardedBackend`.

    httpx2 does not take a network backend directly, so the pool is rebuilt after
    construction. Covered by tests; re-check on httpx2 upgrades.
    """

    def __init__(self, backend: GuardedBackend) -> None:
        super().__init__(trust_env=False, http2=False, retries=0)
        self._pool = httpcore2.ConnectionPool(
            ssl_context=httpx2.create_ssl_context(verify=True, trust_env=False),
            max_connections=4,
            http1=True,
            http2=False,
            retries=0,
            network_backend=backend,
        )


class _NoCookies(http.cookiejar.DefaultCookiePolicy):
    def set_ok(self, cookie, request):  # noqa: ANN001, ANN201
        return False

    def return_ok(self, cookie, request):  # noqa: ANN001, ANN201
        return False


# --- policy and results ------------------------------------------------------------


@dataclass(frozen=True)
class FetchLimits:
    connect_timeout_s: float = 5.0
    read_timeout_s: float = 15.0
    total_timeout_s: float = 30.0
    max_redirects: int = 5
    max_html_bytes: int = 10 * 1024 * 1024
    max_pdf_bytes: int = 25 * 1024 * 1024
    max_feed_bytes: int = 5 * 1024 * 1024
    max_robots_bytes: int = 512 * 1024
    max_api_bytes: int = 5 * 1024 * 1024
    politeness_s: float = 1.0


@dataclass(frozen=True)
class FetchResult:
    url: str  # the URL requested first
    final_url: str
    status: int
    content_type: str  # after sniffing
    charset: str | None  # from the Content-Type header, if any
    body: bytes
    redirects: int
    # Validators for conditional requests (feeds). A 304 result has an empty body.
    etag: str | None = None
    last_modified: str | None = None

    @property
    def not_modified(self) -> bool:
        return self.status == 304


_VALIDATOR_MAX = 512


def _validators(response: httpx2.Response) -> tuple[str | None, str | None]:
    etag = response.headers.get("etag") or None
    modified = response.headers.get("last-modified") or None
    return (
        etag if etag and len(etag) <= _VALIDATOR_MAX else None,
        modified if modified and len(modified) <= _VALIDATOR_MAX else None,
    )


class RobotsChecker(Protocol):
    def check(self, url: str, timeouts: "Timeouts | None" = None) -> None: ...


def _retry_after(response: httpx2.Response) -> timedelta | None:
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return timedelta(seconds=max(0, int(value)))
    except ValueError:
        try:
            delta = parsedate_to_datetime(value).timestamp() - time.time()
            return timedelta(seconds=max(0.0, delta))
        except (TypeError, ValueError):
            return None


def _status_error(response: httpx2.Response) -> JobError:
    code = response.status_code
    if code in (429, 503):
        return JobError(
            f"http_{code}",
            "Server asked to slow down.",
            transient=True,
            retry_after=_retry_after(response),
        )
    if code >= 500:
        return JobError(f"http_{code}", "Server error.", transient=True)
    return JobError(f"http_{code}", f"The server answered HTTP {code}.")


def sniff(body: bytes, declared: str) -> str | None:
    """The content type the bytes really are, or None if unsupported."""
    head = body[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if body.startswith(b"%PDF-"):
        return PDF
    looks_markup = head.startswith(b"<")
    if declared in HTML_TYPES and looks_markup:
        return "text/html"
    if declared in FEED_TYPES and looks_markup:
        return declared
    if declared == TEXT and b"\x00" not in body[:65536]:
        return TEXT
    if declared in JSON_TYPES and head[:1] in (b"{", b"["):
        return declared
    if declared in ("", "application/octet-stream") and (
        head.startswith(b"<!doctype html") or head.startswith(b"<html")
    ):
        return "text/html"
    return None


_FEED_ROOTS = (b"<?xml", b"<rss", b"<feed", b"<rdf:rdf")


def looks_like_feed(body: bytes) -> bool:
    """XML whose first markup could be a feed. Many servers label feeds text/html or
    application/octet-stream; the feed parser decides whether it really is RSS or Atom."""
    head = body[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return head.startswith(_FEED_ROOTS)


_ALLOWED: dict[Purpose, frozenset[str]] = {
    "page": HTML_TYPES | {PDF, TEXT},
    "feed": FEED_TYPES,
    "robots": frozenset({TEXT}),
    "api": JSON_TYPES,
    "api_text": JSON_TYPES | HTML_TYPES | {TEXT},
}


@dataclass(frozen=True)
class Timeouts:
    """Per-call limits for a slow API (GDELT answers in 12-25 s, OSINT_DESIGN.md §1.1)."""

    connect_s: float
    read_s: float
    total_s: float


# --- fetcher ------------------------------------------------------------------------


@dataclass
class SafeFetcher:
    limits: FetchLimits = field(default_factory=FetchLimits)
    transport: httpx2.BaseTransport | None = None  # tests inject httpx2.MockTransport
    robots: RobotsChecker | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    user_agent: str = USER_AGENT

    def __post_init__(self) -> None:
        self._last_hit: dict[str, float] = {}
        self._lock = threading.Lock()
        if self.transport is None:
            self.transport = GuardedTransport(GuardedBackend())

    def _polite(self, host: str) -> None:
        with self._lock:
            now = self.clock()
            wait = self._last_hit.get(host, -1e9) + self.limits.politeness_s - now
            self._last_hit[host] = now + max(0.0, wait)
        if wait > 0:
            self.sleep(wait)

    def _client(self, timeouts: "Timeouts | None" = None) -> httpx2.Client:
        lim = self.limits
        connect = timeouts.connect_s if timeouts else lim.connect_timeout_s
        read = timeouts.read_s if timeouts else lim.read_timeout_s
        return httpx2.Client(
            transport=self.transport,
            follow_redirects=False,
            trust_env=False,
            cookies=http.cookiejar.CookieJar(policy=_NoCookies()),
            timeout=httpx2.Timeout(connect=connect, read=read, write=10.0, pool=5.0),
            headers={"User-Agent": self.user_agent, "Accept": "*/*"},
        )

    def _max_bytes(self, purpose: Purpose, declared: str) -> int:
        lim = self.limits
        if purpose == "robots":
            return lim.max_robots_bytes
        if purpose == "feed":
            return lim.max_feed_bytes
        if purpose in ("api", "api_text"):
            return lim.max_api_bytes
        return lim.max_pdf_bytes if declared == PDF else lim.max_html_bytes

    def fetch(
        self,
        url: str,
        purpose: Purpose = "page",
        conditional: Mapping[str, str] | None = None,
        accept: str | None = None,
        timeouts: Timeouts | None = None,
    ) -> FetchResult:
        """Fetch `url`. Raises JobError with a FETCH_POLICY §8 code on any failure.

        `conditional` carries `If-None-Match` / `If-Modified-Since`; only then is a
        `304 Not Modified` answer returned as a result (empty body) instead of an error.
        `accept` replaces the `Accept` header (API calls ask for JSON).
        """
        conditional_headers = {
            k: v
            for k, v in (conditional or {}).items()
            if k in ("If-None-Match", "If-Modified-Since") and v
        }
        request_headers = dict(conditional_headers)
        if accept:
            request_headers["Accept"] = accept
        started = self.clock()
        deadline = started + (timeouts.total_s if timeouts else self.limits.total_timeout_s)
        current = url
        try:
            with self._client(timeouts) as client:
                for hop in range(self.limits.max_redirects + 1):
                    parts = validate_url(current)
                    host = host_of(current)
                    exempt = purpose in ("api", "api_text") and is_documented_api(current)
                    if purpose != "robots" and self.robots is not None and not exempt:
                        # A slow provider's robots.txt gets the same limits as the call
                        # itself (GDELT's TLS handshake takes about 10 s, OSINT_DESIGN.md §14).
                        self.robots.check(current, timeouts)
                    self._polite(host)
                    with client.stream("GET", current, headers=request_headers) as response:
                        if response.is_redirect and response.status_code != 304:
                            location = response.headers.get("location", "")
                            target = urljoin(current, location)
                            if not location:
                                raise JobError("http_3xx", "Redirect without a Location header.")
                            new = validate_url(target)
                            if (
                                parts.scheme == "https"
                                and new.scheme == "http"
                                and host_of(target) != host
                            ):
                                raise JobError(
                                    "url_not_allowed",
                                    "Redirect from https to http on another host.",
                                )
                            current = target
                            continue
                        if response.status_code == 304 and conditional_headers:
                            etag, modified = _validators(response)
                            result = FetchResult(
                                url=url,
                                final_url=current,
                                status=304,
                                content_type="",
                                charset=None,
                                body=b"",
                                redirects=hop,
                                etag=etag,
                                last_modified=modified,
                            )
                        elif response.status_code >= 400 or response.status_code == 304:
                            raise _status_error(response)
                        else:
                            result = self._read(response, url, current, purpose, hop, deadline)
                    logger.info(
                        "fetch completed",
                        extra={
                            "host": host_of(result.final_url),
                            "status": result.status,
                            "bytes": len(result.body),
                            "content_type": result.content_type,
                            "redirects": hop,
                            "duration_ms": round((self.clock() - started) * 1000),
                        },
                    )
                    return result
                raise JobError(
                    "too_many_redirects", f"More than {self.limits.max_redirects} redirects."
                )
        except UrlNotAllowed as exc:
            raise JobError("url_not_allowed", exc.message) from exc
        except AddressBlocked as exc:
            raise JobError("blocked_address", "The host resolves to a non-public address.") from exc
        except httpx2.TimeoutException as exc:
            raise JobError("timeout", "No response in time.", transient=True) from exc
        except httpx2.DecodingError as exc:
            raise JobError("decoding_error", "The response body could not be decoded.") from exc
        except (httpx2.TransportError, httpcore2.ConnectError) as exc:
            raise JobError("connection_error", type(exc).__name__, transient=True) from exc

    def _read(
        self,
        response: httpx2.Response,
        url: str,
        final_url: str,
        purpose: Purpose,
        hops: int,
        deadline: float,
    ) -> FetchResult:
        header = response.headers.get("content-type", "")
        declared = header.split(";")[0].strip().lower()
        charset = response.charset_encoding
        limit = self._max_bytes(purpose, declared)
        length = response.headers.get("content-length")
        if length and length.isdigit() and int(length) > limit:
            raise JobError("too_large", f"Content-Length {length} exceeds {limit} bytes.")
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():  # decoded: limits apply after decompression
            size += len(chunk)
            if size > limit:
                raise JobError("too_large", f"Body exceeds {limit} bytes.")
            if self.clock() > deadline:
                raise JobError("timeout", "Total time limit exceeded.", transient=True)
            chunks.append(chunk)
        body = b"".join(chunks)
        effective = sniff(body, declared)
        if effective is None and purpose == "robots":
            effective = TEXT
        if (
            effective is None
            and purpose == "api_text"
            and declared in HTML_TYPES | {TEXT}
            and b"\x00" not in body[:65536]
        ):
            # GDELT labels a one-line plain error message text/html (OSINT_DESIGN.md §1.1).
            effective = TEXT
        if purpose == "feed" and effective not in FEED_TYPES and looks_like_feed(body):
            effective = "application/xml"
        if effective is None or effective not in _ALLOWED[purpose]:
            if purpose == "feed" and effective in HTML_TYPES:
                raise JobError(
                    "unsupported_content_type",
                    "This address serves a web page, not an RSS or Atom feed.",
                )
            raise JobError(
                "unsupported_content_type",
                f"Content type {declared or 'unknown'!r} is not supported.",
            )
        etag, modified = _validators(response)
        return FetchResult(
            url=url,
            final_url=final_url,
            status=response.status_code,
            content_type=effective,
            charset=charset,
            body=body,
            redirects=hops,
            etag=etag,
            last_modified=modified,
        )
