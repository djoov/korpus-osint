"""The fetcher's `api` purpose and the optional contact in the User-Agent."""

import httpx2
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.ingestion.fetcher import USER_AGENT, user_agent
from app.jobs.queue import JobError
from tests.http_mock import Routes, make_fetcher

URL = "https://api.example.org/v1/thing"


def test_api_purpose_accepts_json_only() -> None:
    routes = Routes(
        {
            URL: httpx2.Response(
                200, headers={"content-type": "application/json"}, content=b'{"a":1}'
            ),
            URL + "?rdap": httpx2.Response(
                200, headers={"content-type": "application/rdap+json"}, content=b"[1]"
            ),
            URL + "?html": httpx2.Response(
                200, headers={"content-type": "text/html"}, content=b"<html></html>"
            ),
            URL + "?fake": httpx2.Response(
                200, headers={"content-type": "application/json"}, content=b"<html>"
            ),
        }
    )
    fetcher = make_fetcher(routes)
    assert fetcher.fetch(URL, purpose="api").content_type == "application/json"
    assert fetcher.fetch(URL + "?rdap", purpose="api").content_type == "application/rdap+json"
    for suffix in ("?html", "?fake"):
        with pytest.raises(JobError) as exc:
            fetcher.fetch(URL + suffix, purpose="api")
        assert exc.value.code == "unsupported_content_type"
    with pytest.raises(JobError):  # JSON is not a page
        fetcher.fetch(URL, purpose="page")


def test_api_size_limit() -> None:
    routes = Routes(
        {
            URL: httpx2.Response(
                200,
                headers={"content-type": "application/json"},
                content=b"[" + b"1," * 600 + b"1]",
            )
        }
    )
    with pytest.raises(JobError) as exc:
        make_fetcher(routes, max_api_bytes=1024).fetch(URL, purpose="api")
    assert exc.value.code == "too_large"


def test_accept_header_is_sent_and_is_not_a_conditional_request() -> None:
    routes = Routes({URL: httpx2.Response(304)})
    fetcher = make_fetcher(routes)
    with pytest.raises(JobError) as exc:
        fetcher.fetch(URL, purpose="api", accept="application/json")
    assert exc.value.code == "http_304"  # 304 is a result only for conditional requests
    assert routes.requests[-1].headers["accept"] == "application/json"


def test_user_agent_contact() -> None:
    assert user_agent("") == USER_AGENT
    assert user_agent("https://example.org/korpus").endswith(
        "(local investigative research tool; https://example.org/korpus)"
    )


@pytest.mark.parametrize("value", ["ops@example.org", "https://example.org/contact", " a@b.co "])
def test_contact_setting_accepts_url_or_email(value: str) -> None:
    settings = Settings(_env_file=None, db_password="x", contact=value)  # type: ignore[call-arg]
    assert settings.contact == value.strip()


@pytest.mark.parametrize(
    "value", ["not a contact", "ops@example", "x) evil (", "ftp://example.org", "a@b.co; x"]
)
def test_contact_setting_rejects_other_text(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, db_password="x", contact=value)  # type: ignore[call-arg]


def test_api_text_reads_plain_error_pages_but_api_does_not() -> None:
    """GDELT reports a bad query as `200 text/html` holding one line of plain text."""
    routes = Routes(
        {
            URL: httpx2.Response(
                200, headers={"content-type": "text/html"}, content=b"Invalid query."
            )
        }
    )
    fetcher = make_fetcher(routes)
    result = fetcher.fetch(URL, purpose="api_text")
    assert (result.content_type, result.body) == ("text/plain", b"Invalid query.")
    with pytest.raises(JobError) as exc:
        fetcher.fetch(URL, purpose="api")
    assert exc.value.code == "unsupported_content_type"


def test_per_call_timeouts_bound_the_whole_request() -> None:
    from app.ingestion.fetcher import Timeouts

    clock = iter([0.0, 0.0, 100.0, 100.0, 100.0])
    routes = Routes(
        {URL: httpx2.Response(200, headers={"content-type": "application/json"}, content=b"{}")}
    )
    fetcher = make_fetcher(routes)
    fetcher.clock = lambda: next(clock, 100.0)
    with pytest.raises(JobError) as exc:
        fetcher.fetch(URL, purpose="api", timeouts=Timeouts(connect_s=1, read_s=1, total_s=5))
    assert exc.value.code == "timeout"


def test_the_robots_check_gets_the_calls_timeouts() -> None:
    """GDELT's TLS handshake takes about 10 s: its robots.txt must not use the 5 s default
    (live check 2026-11-27, OSINT_DESIGN.md §14)."""
    from types import SimpleNamespace

    from app.ingestion.fetcher import Timeouts
    from app.ingestion.robots import RobotsCache

    slow = Timeouts(connect_s=30, read_s=60, total_s=90)
    seen: list[object] = []

    class Recorder:
        def check(self, url: str, timeouts: object = None) -> None:
            seen.append(timeouts)

    routes = Routes(
        {URL: httpx2.Response(200, headers={"content-type": "application/json"}, content=b"{}")}
    )
    fetcher = make_fetcher(routes)
    fetcher.robots = Recorder()
    fetcher.fetch(URL, purpose="api", timeouts=slow)
    fetcher.fetch(URL, purpose="api")
    assert seen == [slow, None]

    # And the robots.txt request itself is made with them.
    asked: list[object] = []

    class Spy:
        def fetch(
            self, url: str, purpose: str = "page", timeouts: object = None
        ) -> SimpleNamespace:
            asked.append((url, purpose, timeouts))
            return SimpleNamespace(body=b"User-agent: *\nAllow: /\n")

    RobotsCache(Spy()).check(URL, slow)  # type: ignore[arg-type]
    assert asked == [("https://api.example.org/robots.txt", "robots", slow)]
