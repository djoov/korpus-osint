"""SafeFetcher (FETCH_POLICY.md). The network guard is tested at three levels:
MockTransport for HTTP behaviour, a fake resolver for address checks, and real
sockets against a local server for the httpx2 transport wiring."""

import gzip
import http.server
import threading
from collections.abc import Iterator
from datetime import timedelta

import httpcore2
import httpx2
import pytest

from app.ingestion.fetcher import (
    PDF,
    USER_AGENT,
    AddressBlocked,
    FetchLimits,
    GuardedBackend,
    GuardedTransport,
    SafeFetcher,
)
from app.jobs.queue import JobError
from tests.http_mock import Routes, html, make_fetcher, redirect

URL = "https://news.example.org/a"


def _error(fetcher: SafeFetcher, url: str = URL, purpose: str = "page") -> JobError:
    with pytest.raises(JobError) as caught:
        fetcher.fetch(url, purpose)  # type: ignore[arg-type]
    return caught.value


# --- success path -----------------------------------------------------------------


def test_fetches_html_with_identity_and_no_credentials() -> None:
    routes = Routes({URL: html()})

    result = make_fetcher(routes).fetch(URL)

    assert (result.status, result.content_type, result.final_url) == (200, "text/html", URL)
    assert result.charset == "utf-8"
    sent = routes.requests[0]
    assert sent.headers["user-agent"] == USER_AGENT
    assert "cookie" not in sent.headers
    assert "authorization" not in sent.headers


def test_follows_redirects_and_reports_final_url() -> None:
    routes = Routes(
        {
            URL: redirect("/b", 301),
            "https://news.example.org/b": redirect("https://www.example.org/c"),
            "https://www.example.org/c": html(),
        }
    )

    result = make_fetcher(routes).fetch(URL)

    assert result.final_url == "https://www.example.org/c"
    assert result.redirects == 2


def test_cookies_set_during_redirects_are_not_sent_back() -> None:
    routes = Routes(
        {
            URL: httpx2.Response(302, headers={"location": "/b", "set-cookie": "sid=abc; Path=/"}),
            "https://news.example.org/b": html(),
        }
    )

    make_fetcher(routes).fetch(URL)

    assert "cookie" not in routes.requests[1].headers


@pytest.mark.parametrize(
    ("declared", "body", "expected"),
    [
        ("text/html", b"<!doctype html><p>x</p>", "text/html"),
        ("application/xhtml+xml", b"<?xml version='1.0'?><html/>", "text/html"),
        ("text/plain; charset=utf-8", b"plain words", "text/plain"),
        ("application/pdf", b"%PDF-1.7\n...", PDF),
        ("text/html", b"%PDF-1.4 mislabelled", PDF),  # bytes win over the header
        ("application/octet-stream", b"<!DOCTYPE html><html></html>", "text/html"),
    ],
)
def test_content_type_is_sniffed(declared: str, body: bytes, expected: str) -> None:
    routes = Routes({URL: httpx2.Response(200, headers={"content-type": declared}, content=body)})

    assert make_fetcher(routes).fetch(URL).content_type == expected


@pytest.mark.parametrize(
    ("declared", "body"),
    [
        ("image/png", b"\x89PNG\r\n\x1a\n"),
        ("text/html", b"\x89PNG\r\n\x1a\n not markup"),
        ("application/zip", b"PK\x03\x04"),
        ("text/plain", b"binary\x00data"),
        ("application/rss+xml", b"<rss></rss>"),  # feeds are not pages
    ],
)
def test_unsupported_content_is_rejected(declared: str, body: bytes) -> None:
    routes = Routes({URL: httpx2.Response(200, headers={"content-type": declared}, content=body)})

    error = _error(make_fetcher(routes))

    assert error.code == "unsupported_content_type" and not error.transient


# --- redirects and URL policy ---------------------------------------------------------


@pytest.mark.parametrize(
    "target",
    [
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost:80/",
        "http://[::1]/",
        "file:///etc/passwd",
        "https://news.example.org:8443/",
    ],
)
def test_redirect_to_forbidden_target_is_refused(target: str) -> None:
    routes = Routes({URL: redirect(target)})

    error = _error(make_fetcher(routes))

    assert error.code == "url_not_allowed" and not error.transient
    assert len(routes.requests) == 1  # the forbidden target was never requested


def test_https_to_http_downgrade_only_on_the_same_host() -> None:
    same = Routes({URL: redirect("http://news.example.org/a"), "http://news.example.org/a": html()})
    other = Routes({URL: redirect("http://other.example.org/a")})

    assert make_fetcher(same).fetch(URL).final_url == "http://news.example.org/a"
    assert _error(make_fetcher(other)).code == "url_not_allowed"


def test_redirect_limit() -> None:
    routes = Routes({f"https://news.example.org/{i}": redirect(f"/{i + 1}") for i in range(10)})

    error = _error(make_fetcher(routes), "https://news.example.org/0")

    assert error.code == "too_many_redirects"
    assert len(routes.requests) == 6  # the first request plus 5 redirects


def test_submitted_url_is_validated_too() -> None:
    assert _error(make_fetcher(Routes()), "http://10.0.0.5/").code == "url_not_allowed"


# --- status codes -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "transient"),
    [
        (404, "http_404", False),
        (403, "http_403", False),
        (401, "http_401", False),
        (410, "http_410", False),
        (500, "http_500", True),
        (502, "http_502", True),
        (429, "http_429", True),
        (503, "http_503", True),
    ],
)
def test_http_errors_map_to_codes(status: int, code: str, transient: bool) -> None:
    error = _error(make_fetcher(Routes({URL: html(status=status)})))

    assert (error.code, error.transient) == (code, transient)


def test_retry_after_seconds_is_passed_on() -> None:
    routes = Routes({URL: html(status=429, **{"retry-after": "120"})})

    assert _error(make_fetcher(routes)).retry_after == timedelta(seconds=120)


# --- limits -----------------------------------------------------------------------


def test_declared_length_over_limit_is_refused_before_reading() -> None:
    routes = Routes({URL: html("<p>x</p>", **{"content-length": "999999"})})

    assert _error(make_fetcher(routes, max_html_bytes=1000)).code == "too_large"


def test_streamed_body_over_limit_is_refused() -> None:
    routes = Routes(
        {URL: httpx2.Response(200, headers={"content-type": "text/html"}, content=b"<p>" * 1000)}
    )

    assert _error(make_fetcher(routes, max_html_bytes=1000)).code == "too_large"


def test_limit_applies_after_decompression() -> None:
    bomb = gzip.compress(b"<p>" + b"a" * 5_000_000)  # about 5 KB on the wire
    routes = Routes(
        {
            URL: httpx2.Response(
                200,
                headers={"content-type": "text/html", "content-encoding": "gzip"},
                stream=httpx2.ByteStream(bomb),
            )
        }
    )

    assert len(bomb) < 100_000
    assert _error(make_fetcher(routes, max_html_bytes=1_000_000)).code == "too_large"


def test_pdf_gets_the_larger_limit() -> None:
    body = b"%PDF-1.7" + b"0" * 2000
    routes = Routes({URL: httpx2.Response(200, headers={"content-type": PDF}, content=body)})

    result = make_fetcher(routes, max_html_bytes=1024, max_pdf_bytes=4096).fetch(URL)

    assert result.content_type == PDF


def test_total_deadline() -> None:
    ticks = iter(range(0, 1000, 20))  # every clock read advances 20 s
    routes = Routes({URL: html()})
    fetcher = SafeFetcher(
        FetchLimits(politeness_s=0, total_timeout_s=30),
        transport=httpx2.MockTransport(routes),
        sleep=lambda _s: None,
        clock=lambda: float(next(ticks)),
    )

    error = _error(fetcher)

    assert error.code == "timeout" and error.transient


# --- transport failures ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "code", "transient"),
    [
        (httpx2.ReadTimeout("slow"), "timeout", True),
        (httpx2.ConnectTimeout("slow"), "timeout", True),
        (httpx2.ConnectError("refused"), "connection_error", True),
        (httpx2.RemoteProtocolError("bad"), "connection_error", True),
        (AddressBlocked("evil.example"), "blocked_address", False),
    ],
)
def test_transport_errors_map_to_codes(exc: Exception, code: str, transient: bool) -> None:
    def boom(request: httpx2.Request) -> httpx2.Response:
        raise exc

    fetcher = SafeFetcher(
        FetchLimits(politeness_s=0), transport=httpx2.MockTransport(boom), sleep=lambda _s: None
    )

    error = _error(fetcher)

    assert (error.code, error.transient) == (code, transient)


def test_corrupt_compressed_body_is_a_permanent_error() -> None:
    routes = Routes(
        {
            URL: httpx2.Response(
                200,
                headers={"content-type": "text/html", "content-encoding": "gzip"},
                stream=httpx2.ByteStream(b"not gzip at all"),
            )
        }
    )

    error = _error(make_fetcher(routes))

    assert (error.code, error.transient) == ("decoding_error", False)


# --- politeness and robots hook -------------------------------------------------------


def test_one_request_per_second_per_host() -> None:
    now = [100.0]
    slept: list[float] = []
    routes = Routes(
        {URL: html(), "https://news.example.org/b": html(), "https://other.example/": html()}
    )
    fetcher = SafeFetcher(
        FetchLimits(politeness_s=1.0),
        transport=httpx2.MockTransport(routes),
        sleep=slept.append,
        clock=lambda: now[0],
    )

    fetcher.fetch(URL)
    fetcher.fetch("https://news.example.org/b")  # same host, same instant
    fetcher.fetch("https://other.example/")  # different host

    assert slept == [1.0]


def test_robots_checker_runs_for_pages_but_not_for_robots_itself() -> None:
    checked: list[str] = []

    class Recorder:
        def check(self, url: str, timeouts: object = None) -> None:
            checked.append(url)

    routes = Routes({URL: html(), "https://news.example.org/robots.txt": html("User-agent: *")})
    fetcher = make_fetcher(routes)
    fetcher.robots = Recorder()

    fetcher.fetch(URL)
    fetcher.fetch("https://news.example.org/robots.txt", "robots")

    assert checked == [URL]


# --- connect-time guard ---------------------------------------------------------------


class FakeInner:
    def __init__(self) -> None:
        self.connected: list[tuple[str, int]] = []

    def connect_tcp(self, host, port, *_args):  # noqa: ANN001, ANN002, ANN201
        self.connected.append((host, port))
        return "stream"


def _guard(*answers: list[str]) -> tuple[GuardedBackend, FakeInner]:
    replies = iter(answers)
    backend = GuardedBackend(resolver=lambda _h, _p: next(replies))
    inner = FakeInner()
    backend._inner = inner  # type: ignore[assignment]
    return backend, inner


def test_guard_connects_to_the_validated_address_not_the_name() -> None:
    backend, inner = _guard(["93.184.216.34"])

    assert backend.connect_tcp("news.example.org", 443) == "stream"
    assert inner.connected == [("93.184.216.34", 443)]


@pytest.mark.parametrize(
    "answer",
    [["127.0.0.1"], ["10.0.0.7"], ["93.184.216.34", "192.168.1.1"], ["::ffff:127.0.0.1"], ["::1"]],
)
def test_guard_blocks_if_any_resolved_address_is_not_public(answer: list[str]) -> None:
    backend, inner = _guard(answer)

    with pytest.raises(AddressBlocked):
        backend.connect_tcp("evil.example", 80)
    assert inner.connected == []


def test_guard_defeats_dns_rebinding() -> None:
    # The name is public when first looked up and private on the next lookup.
    backend, inner = _guard(["93.184.216.34"], ["127.0.0.1"])

    backend.connect_tcp("rebind.example", 80)
    with pytest.raises(AddressBlocked):
        backend.connect_tcp("rebind.example", 80)
    assert inner.connected == [("93.184.216.34", 80)]


def test_guard_turns_dns_failure_into_connect_error() -> None:
    def fail(_h: str, _p: int) -> list[str]:
        raise OSError("no such host")

    with pytest.raises(httpcore2.ConnectError):
        GuardedBackend(resolver=fail).connect_tcp("nowhere.example", 443)


def test_guard_refuses_unix_sockets() -> None:
    with pytest.raises(AddressBlocked):
        GuardedBackend().connect_unix_socket("/var/run/docker.sock")


# --- real sockets: the httpx2 transport really uses the guard -------------------------


class _Hello(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = f"ua={self.headers.get('User-Agent')}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def local_server() -> Iterator[int]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Hello)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _loopback(_h: str, _p: int) -> list[str]:
    return ["127.0.0.1"]


def test_transport_connects_through_the_guard(local_server: int) -> None:
    backend = GuardedBackend(resolver=_loopback, allow_private=frozenset({"127.0.0.1"}))
    with httpx2.Client(transport=GuardedTransport(backend)) as client:
        response = client.get(f"http://korpus-test.example:{local_server}/")

    assert response.status_code == 200


def test_transport_blocks_loopback_without_the_test_allowance(local_server: int) -> None:
    with httpx2.Client(transport=GuardedTransport(GuardedBackend(resolver=_loopback))) as client:
        with pytest.raises(AddressBlocked):
            client.get(f"http://korpus-test.example:{local_server}/")


def test_transport_ignores_proxy_environment(
    local_server: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")  # nothing listens there
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    backend = GuardedBackend(resolver=_loopback, allow_private=frozenset({"127.0.0.1"}))

    with httpx2.Client(transport=GuardedTransport(backend), trust_env=False) as client:
        response = client.get(f"http://korpus-test.example:{local_server}/")

    assert response.status_code == 200


# --- feeds (Milestone 2D) -----------------------------------------------------------

FEED_URL = "https://news.example.org/feed.xml"
RSS_BYTES = b"<?xml version='1.0'?><rss version='2.0'><channel><title>T</title></channel></rss>"


def _feed_response(declared: str = "application/rss+xml", **headers: str) -> httpx2.Response:
    return httpx2.Response(200, headers={"content-type": declared, **headers}, content=RSS_BYTES)


def test_feed_validators_are_returned() -> None:
    routes = Routes(
        {
            FEED_URL: _feed_response(
                etag='"v1"', **{"last-modified": "Mon, 09 Nov 2026 08:00:00 GMT"}
            )
        }
    )

    result = make_fetcher(routes).fetch(FEED_URL, "feed")

    assert (result.content_type, result.etag, result.last_modified) == (
        "application/rss+xml",
        '"v1"',
        "Mon, 09 Nov 2026 08:00:00 GMT",
    )
    assert not result.not_modified


def test_conditional_request_can_answer_not_modified() -> None:
    routes = Routes({FEED_URL: httpx2.Response(304, headers={"etag": '"v1"'})})

    result = make_fetcher(routes).fetch(
        FEED_URL, "feed", conditional={"If-None-Match": '"v1"', "If-Modified-Since": ""}
    )

    assert result.not_modified
    assert (result.body, result.etag) == (b"", '"v1"')
    sent = routes.requests[0].headers
    assert sent["if-none-match"] == '"v1"'
    assert "if-modified-since" not in sent  # empty values are not sent


def test_not_modified_without_a_conditional_request_is_an_error() -> None:
    routes = Routes({FEED_URL: httpx2.Response(304)})

    assert _error(make_fetcher(routes), FEED_URL, "feed").code == "http_304"


def test_only_conditional_headers_can_be_added() -> None:
    routes = Routes({FEED_URL: _feed_response()})

    make_fetcher(routes).fetch(
        FEED_URL, "feed", conditional={"Authorization": "Bearer x", "Cookie": "a=b"}
    )

    sent = routes.requests[0].headers
    assert "authorization" not in sent
    assert "cookie" not in sent


@pytest.mark.parametrize("declared", ["text/html", "application/octet-stream", "text/plain", ""])
def test_feed_with_a_wrong_label_is_recognized_by_content(declared: str) -> None:
    routes = Routes({FEED_URL: _feed_response(declared)})

    assert make_fetcher(routes).fetch(FEED_URL, "feed").content_type == "application/xml"


def test_web_page_given_as_a_feed_is_explained() -> None:
    routes = Routes({FEED_URL: html()})

    error = _error(make_fetcher(routes), FEED_URL, "feed")

    assert error.code == "unsupported_content_type"
    assert "web page" in error.detail


def test_feed_size_limit() -> None:
    routes = Routes({FEED_URL: _feed_response()})

    error = _error(make_fetcher(routes, max_feed_bytes=10), FEED_URL, "feed")

    assert error.code == "too_large"
