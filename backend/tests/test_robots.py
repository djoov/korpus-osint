import httpx2
import pytest

from app.ingestion.fetcher import AddressBlocked
from app.ingestion.robots import RobotsCache
from app.jobs.queue import JobError
from tests.http_mock import Routes, html, make_fetcher, redirect

ROBOTS = "https://news.example.org/robots.txt"
PAGE = "https://news.example.org/berita/1"


def robots_txt(body: str, status: int = 200) -> httpx2.Response:
    return httpx2.Response(status, headers={"content-type": "text/plain"}, content=body.encode())


def _setup(robots: httpx2.Response, clock: list[float] | None = None) -> tuple[Routes, RobotsCache]:
    routes = Routes({ROBOTS: robots, PAGE: html(), "https://news.example.org/private/x": html()})
    fetcher = make_fetcher(routes)
    t = clock or [0.0]
    cache = RobotsCache(fetcher, clock=lambda: t[0])
    fetcher.robots = cache
    return routes, cache


@pytest.mark.parametrize(
    "rules",
    [
        "User-agent: *\nDisallow: /",
        "User-agent: Korpus\nDisallow: /",
        "User-agent: *\nDisallow: /berita/",
    ],
)
def test_disallowed_url_is_blocked_permanently(rules: str) -> None:
    routes, cache = _setup(robots_txt(rules))

    with pytest.raises(JobError) as caught:
        cache.check(PAGE)

    assert (caught.value.code, caught.value.transient) == ("blocked_by_robots", False)


def test_rules_for_other_agents_do_not_apply() -> None:
    _, cache = _setup(robots_txt("User-agent: OtherBot\nDisallow: /"))

    cache.check(PAGE)


def test_path_specific_rules() -> None:
    _, cache = _setup(robots_txt("User-agent: *\nDisallow: /private/"))

    cache.check(PAGE)
    with pytest.raises(JobError):
        cache.check("https://news.example.org/private/x")


@pytest.mark.parametrize("status", [404, 410, 403])
def test_missing_robots_txt_allows_everything(status: int) -> None:
    _, cache = _setup(robots_txt("", status))

    cache.check(PAGE)


@pytest.mark.parametrize("status", [500, 503])
def test_server_error_on_robots_txt_is_transient(status: int) -> None:
    _, cache = _setup(robots_txt("", status))

    with pytest.raises(JobError) as caught:
        cache.check(PAGE)

    assert (caught.value.code, caught.value.transient) == ("robots_unavailable", True)


def test_result_is_cached_per_origin_for_an_hour() -> None:
    clock = [0.0]
    routes, cache = _setup(robots_txt("User-agent: *\nAllow: /"), clock)

    cache.check(PAGE)
    cache.check("https://news.example.org/other")
    clock[0] = 3599
    cache.check(PAGE)
    assert sum(str(r.url) == ROBOTS for r in routes.requests) == 1

    clock[0] = 3601
    cache.check(PAGE)
    assert sum(str(r.url) == ROBOTS for r in routes.requests) == 2


def test_page_fetch_consults_robots_first() -> None:
    routes, cache = _setup(robots_txt("User-agent: *\nDisallow: /"))
    fetcher = make_fetcher(routes)
    fetcher.robots = cache

    with pytest.raises(JobError) as caught:
        fetcher.fetch(PAGE)

    assert caught.value.code == "blocked_by_robots"
    assert [str(r.url) for r in routes.requests] == [ROBOTS]  # the page was never requested


@pytest.mark.parametrize(
    ("robots_route", "code"),
    [
        (redirect("http://127.0.0.1/robots.txt"), "url_not_allowed"),
        ("blocked", "blocked_address"),
    ],
)
def test_policy_errors_on_robots_txt_are_permanent(robots_route: object, code: str) -> None:
    # Regression: a host that resolves to a private address used to surface as a
    # transient robots_unavailable and was retried three times.
    def blocked(_request: httpx2.Request) -> httpx2.Response:
        raise AddressBlocked("127.0.0.1.nip.io")

    route = blocked if robots_route == "blocked" else robots_route
    _, cache = _setup(route)  # type: ignore[arg-type]

    with pytest.raises(JobError) as caught:
        cache.check(PAGE)

    assert (caught.value.code, caught.value.transient) == (code, False)
