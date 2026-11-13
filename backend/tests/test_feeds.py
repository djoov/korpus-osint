"""RSS/Atom feeds end to end: API → poll_feed job → sources → fetch_source jobs (mocked)."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import CLIENT_HEADER
from app.feeds.models import Feed
from app.feeds.poller import PollFeedHandler
from app.ingestion.handlers import FetchSourceHandler
from app.ingestion.robots import RobotsCache
from app.jobs.models import IngestionJob
from app.jobs.worker import Worker
from app.sources.models import Source
from app.storage.blobs import LocalBlobStore
from tests.factories import make_case, make_source
from tests.http_mock import Routes, html, make_fetcher

FEED = "https://kabar.example.org/rss/nasional.xml"
ROBOTS = "https://kabar.example.org/robots.txt"
ARTICLE = "https://kabar.example.org/berita/{n}"


def rss(*items: tuple[int, str], title: str = "Kabar Contoh - Nasional") -> bytes:
    """An RSS 2.0 feed with (article number, pubDate) items, in the given order."""
    body = "".join(
        f"<item><title>Berita {n}</title><link>{ARTICLE.format(n=n)}</link>"
        f"<pubDate>{date}</pubDate><dc:creator>Penulis {n}</dc:creator></item>"
        for n, date in items
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
        f"<title>{title}</title><link>https://kabar.example.org/</link>{body}"
        "</channel></rss>"
    ).encode()


WEEKDAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")  # 1 Nov 2026 is a Sunday


def day(n: int) -> str:
    """RFC 822 date on day `n` of November 2026."""
    return f"{WEEKDAYS[(n - 1) % 7]}, {n:02d} Nov 2026 08:00:00 +0700"


def feed_response(body: bytes, **headers: str) -> httpx2.Response:
    return httpx2.Response(
        200, headers={"content-type": "application/rss+xml", **headers}, content=body
    )


@pytest.fixture
def routes() -> Routes:
    routes = Routes(
        {FEED: feed_response(rss((1, day(1)), (2, day(2)))), ROBOTS: httpx2.Response(404)}
    )
    for n in range(1, 80):
        routes[ARTICLE.format(n=n)] = html()
    return routes


@pytest.fixture
def run_jobs(
    routes: Routes, session_factory: sessionmaker[Session], blobs: LocalBlobStore
) -> Callable[..., int]:
    """Processes due jobs. With `kinds`, other jobs are held back (and stay queued)."""
    fetcher = make_fetcher(routes)
    fetcher.robots = RobotsCache(fetcher)
    worker = Worker(
        session_factory,
        {"poll_feed": PollFeedHandler(fetcher), "fetch_source": FetchSourceHandler(fetcher, blobs)},
        threads=0,
    )

    def hold(kinds: tuple[str, ...], held: set[uuid.UUID]) -> None:
        with session_factory() as session:
            ids = session.scalars(
                update(IngestionJob)
                .where(
                    IngestionJob.status == "queued",
                    IngestionJob.kind.not_in(kinds),
                    IngestionJob.next_attempt_at <= func.now(),
                )
                .values(next_attempt_at=func.now() + func.make_interval(0, 0, 0, 1))
                .returning(IngestionJob.id)
            ).all()
            session.commit()
        held.update(ids)

    def run(*kinds: str) -> int:
        held: set[uuid.UUID] = set()
        n = 0
        while True:
            if kinds:
                hold(kinds, held)
            if not worker.run_once():
                break
            n += 1
        if held:
            with session_factory() as session:
                session.execute(
                    update(IngestionJob)
                    .where(IngestionJob.id.in_(held))
                    .values(next_attempt_at=func.now())
                )
                session.commit()
        return n

    return run


def _register(client: TestClient, case_id: uuid.UUID, url: str = FEED) -> dict:
    return client.post(f"/api/cases/{case_id}/feeds", json={"url": url}).json()


def _feed(client: TestClient, feed_id: str) -> dict:
    return client.get(f"/api/feeds/{feed_id}").json()


def _sources(session: Session) -> list[Source]:
    session.expire_all()
    return list(session.scalars(select(Source).order_by(Source.created_at)))


def _make_due(session: Session) -> None:
    session.execute(
        update(IngestionJob)
        .where(IngestionJob.status == "queued")
        .values(next_attempt_at=func.now() - func.make_interval(0, 0, 0, 0, 0, 0, 1))
    )
    session.commit()


# --- registration ---------------------------------------------------------------


def test_register_queues_the_first_poll(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = db_client.post(f"/api/cases/{case.id}/feeds", json={"url": FEED})

    assert response.status_code == 202
    body = response.json()
    assert body["duplicate"] is False
    feed = body["feed"]
    assert (feed["status"], feed["submitted_url"], feed["canonical_url"]) == (
        "active",
        FEED,
        FEED,
    )
    assert feed["last_polled_at"] is None
    assert feed["source_count"] == 0
    assert feed["latest_job"]["kind"] == "poll_feed"
    assert feed["latest_job"]["status"] == "queued"
    listed = db_client.get(f"/api/cases/{case.id}/feeds").json()
    assert (listed["total"], [f["id"] for f in listed["items"]]) == (1, [feed["id"]])


def test_same_feed_again_is_a_duplicate(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    first = _register(db_client, case.id)

    response = db_client.post(
        f"/api/cases/{case.id}/feeds", json={"url": "HTTPS://Kabar.Example.org/rss/nasional.xml#x"}
    )

    assert response.status_code == 200
    assert response.json()["duplicate"] is True
    assert response.json()["feed"]["id"] == first["feed"]["id"]
    assert db_session.scalar(select(func.count()).select_from(IngestionJob)) == 1


def test_same_feed_in_another_case_is_independent(
    db_client: TestClient, db_session: Session
) -> None:
    a, b = make_case(db_session), make_case(db_session)

    assert _register(db_client, a.id)["feed"]["id"] != _register(db_client, b.id)["feed"]["id"]


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://kabar.example.org/rss", "scheme"),
        ("http://10.0.0.5/rss", "host"),
        ("http://localhost/rss", "host"),
        ("https://kabar.example.org:8443/rss", "port"),
    ],
)
def test_forbidden_feed_urls_are_rejected(
    db_client: TestClient, db_session: Session, url: str, reason: str
) -> None:
    case = make_case(db_session)

    response = db_client.post(f"/api/cases/{case.id}/feeds", json={"url": url})

    assert response.status_code == 422
    assert response.json()["error"]["details"] == {"reason": reason}
    assert db_session.scalar(select(func.count()).select_from(Feed)) == 0


def test_archived_and_unknown_cases(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session, status="archived", archived_at=func.now())

    archived = db_client.post(f"/api/cases/{case.id}/feeds", json={"url": FEED})
    unknown = db_client.post(f"/api/cases/{uuid.uuid4()}/feeds", json={"url": FEED})
    unknown_list = db_client.get(f"/api/cases/{uuid.uuid4()}/feeds")

    assert (archived.status_code, archived.json()["error"]["code"]) == (409, "case_archived")
    assert unknown.status_code == 404
    assert unknown_list.status_code == 404
    assert db_client.get(f"/api/feeds/{uuid.uuid4()}").json()["error"]["code"] == ("feed_not_found")


def test_registration_needs_the_client_header(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = db_client.post(
        f"/api/cases/{case.id}/feeds", json={"url": FEED}, headers={CLIENT_HEADER: ""}
    )

    assert response.status_code == 403


# --- polling ----------------------------------------------------------------------


def test_poll_turns_entries_into_sources_that_are_then_fetched(
    db_client: TestClient, db_session: Session, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    feed_id = _register(db_client, case.id)["feed"]["id"]

    run_jobs("poll_feed")

    feed = _feed(db_client, feed_id)
    assert feed["title"] == "Kabar Contoh - Nasional"
    assert feed["site_url"] == "https://kabar.example.org/"
    assert (feed["last_new_items"], feed["last_seen_items"], feed["source_count"]) == (2, 2, 2)
    assert feed["last_polled_at"] and feed["last_success_at"]
    assert feed["latest_job"]["status"] == "succeeded"
    older, newer = _sources(db_session)  # oldest article inserted first
    assert newer.submitted_url == ARTICLE.format(n=2)
    assert (newer.source_type, newer.retrieval_method, newer.adapter) == (
        "rss_item",
        "rss_feed",
        "rss/0.1",
    )
    assert str(newer.feed_id) == feed_id
    assert newer.title == "Berita 2"
    assert newer.author == "Penulis 2"
    assert newer.source_name == "Kabar Contoh - Nasional"
    assert newer.published_at_raw == day(2)
    assert newer.status == "pending"

    run_jobs()

    captured = _sources(db_session)
    assert [s.status for s in captured] == ["captured", "captured"]
    # Values from the feed win over what the article page says.
    assert captured[1].title == "Berita 2"
    assert captured[1].author == "Penulis 2"
    detail = db_client.get(f"/api/sources/{newer.id}").json()
    assert detail["feed_id"] == feed_id
    assert detail["documents"][0]["parse_status"] == "parsed"


def test_sources_can_be_listed_per_feed(
    db_client: TestClient, db_session: Session, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    feed_id = _register(db_client, case.id)["feed"]["id"]
    make_source(db_session, case.id)  # added by hand
    run_jobs("poll_feed")

    everything = db_client.get(f"/api/cases/{case.id}/sources").json()
    from_feed = db_client.get(f"/api/cases/{case.id}/sources", params={"feed_id": feed_id}).json()

    assert everything["total"] == 3
    assert from_feed["total"] == 2
    assert {s["feed_id"] for s in from_feed["items"]} == {feed_id}


def test_second_poll_adds_only_new_entries(
    db_client: TestClient, db_session: Session, routes: Routes, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    feed_id = _register(db_client, case.id)["feed"]["id"]
    run_jobs("poll_feed")
    routes[FEED] = feed_response(rss((3, day(3)), (2, day(2)), (1, day(1))))

    response = db_client.post(f"/api/feeds/{feed_id}/poll")
    run_jobs("poll_feed")

    assert response.status_code == 202
    assert response.json()["latest_job"]["status"] == "queued"
    feed = _feed(db_client, feed_id)
    assert (feed["last_new_items"], feed["last_seen_items"], feed["source_count"]) == (1, 3, 3)
    assert len(_sources(db_session)) == 3


def test_unchanged_feed_is_not_downloaded_again(
    db_client: TestClient, db_session: Session, routes: Routes, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    routes[FEED] = feed_response(rss((1, day(1))), etag='"abc"')
    feed_id = _register(db_client, case.id)["feed"]["id"]
    run_jobs("poll_feed")

    def conditional(request: httpx2.Request) -> httpx2.Response:
        if request.headers.get("if-none-match") == '"abc"':
            return httpx2.Response(304, headers={"etag": '"abc"'})
        return feed_response(rss((1, day(1)), (9, day(9))))

    routes[FEED] = conditional
    db_client.post(f"/api/feeds/{feed_id}/poll")
    run_jobs("poll_feed")

    feed = _feed(db_client, feed_id)
    assert (feed["status"], feed["last_new_items"], feed["last_seen_items"]) == ("active", 0, 1)
    assert len(_sources(db_session)) == 1


def test_entry_already_in_the_case_is_left_alone(
    db_client: TestClient, db_session: Session, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    manual = make_source(
        db_session, case.id, submitted_url=ARTICLE.format(n=1), title="Ditambah manual"
    )
    feed_id = _register(db_client, case.id)["feed"]["id"]

    run_jobs("poll_feed")

    assert _feed(db_client, feed_id)["last_new_items"] == 1
    db_session.refresh(manual)
    assert (manual.feed_id, manual.title, manual.source_type) == (
        None,
        "Ditambah manual",
        "web_page",
    )


def test_at_most_the_newest_entries_are_taken(
    db_client: TestClient, db_session: Session, routes: Routes, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    # 60 entries in scrambled order; every one has a date, so dates decide.
    numbers = list(range(1, 61))
    numbers = numbers[::2] + numbers[1::2]
    start = datetime(2026, 9, 1, tzinfo=UTC)
    routes[FEED] = feed_response(
        rss(*((n, (start + timedelta(hours=n)).isoformat()) for n in numbers))
    )
    feed_id = _register(db_client, case.id)["feed"]["id"]

    run_jobs("poll_feed")

    feed = _feed(db_client, feed_id)
    assert (feed["last_seen_items"], feed["last_new_items"]) == (60, 50)
    taken = {int(s.submitted_url.rsplit("/", 1)[1]) for s in _sources(db_session)}
    assert taken == set(range(11, 61))


def test_links_to_private_addresses_are_skipped(
    db_client: TestClient, db_session: Session, routes: Routes, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    routes[FEED] = feed_response(
        b"<rss version='2.0'><channel><title>T</title>"
        b"<item><link>http://127.0.0.1/admin</link></item>"
        b"<item><link>http://intranet/x</link></item>"
        b"<item><link>https://kabar.example.org/berita/5</link></item>"
        b"</channel></rss>"
    )
    feed_id = _register(db_client, case.id)["feed"]["id"]

    run_jobs("poll_feed")

    assert _feed(db_client, feed_id)["last_new_items"] == 1
    assert [s.submitted_url for s in _sources(db_session)] == [ARTICLE.format(n=5)]


def test_poll_while_one_is_queued_is_refused(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    feed_id = _register(db_client, case.id)["feed"]["id"]

    response = db_client.post(f"/api/feeds/{feed_id}/poll")

    assert (response.status_code, response.json()["error"]["code"]) == (409, "poll_in_progress")


def test_poll_in_an_archived_case_is_refused(
    db_client: TestClient, db_session: Session, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    feed_id = _register(db_client, case.id)["feed"]["id"]
    run_jobs("poll_feed")
    db_client.post(f"/api/cases/{case.id}/archive")

    response = db_client.post(f"/api/feeds/{feed_id}/poll")

    assert (response.status_code, response.json()["error"]["code"]) == (409, "case_archived")
    assert db_client.post(f"/api/feeds/{uuid.uuid4()}/poll").status_code == 404


def test_queued_poll_does_nothing_once_the_case_is_archived(
    db_client: TestClient, db_session: Session, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    feed_id = _register(db_client, case.id)["feed"]["id"]
    db_client.post(f"/api/cases/{case.id}/archive")

    run_jobs("poll_feed")

    feed = _feed(db_client, feed_id)
    assert (feed["status"], feed["error_code"]) == ("failed", "case_archived")
    assert _sources(db_session) == []


# --- failures ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (httpx2.Response(404), "http_404"),
        (html(), "unsupported_content_type"),
        (
            httpx2.Response(
                200, headers={"content-type": "application/xml"}, content=b"<note>x</note>"
            ),
            "feed_unreadable",
        ),
    ],
)
def test_permanent_failures_mark_the_feed_failed(
    db_client: TestClient,
    db_session: Session,
    routes: Routes,
    run_jobs: Callable[..., int],
    response: httpx2.Response,
    code: str,
) -> None:
    case = make_case(db_session)
    routes[FEED] = response
    feed_id = _register(db_client, case.id)["feed"]["id"]

    run_jobs("poll_feed")

    feed = _feed(db_client, feed_id)
    assert (feed["status"], feed["error_code"]) == ("failed", code)
    assert feed["error_detail"]
    assert feed["latest_job"]["status"] == "failed"
    assert _sources(db_session) == []


def test_failed_feed_can_be_polled_again_and_recovers(
    db_client: TestClient, db_session: Session, routes: Routes, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    routes[FEED] = httpx2.Response(404)
    feed_id = _register(db_client, case.id)["feed"]["id"]
    run_jobs("poll_feed")
    routes[FEED] = feed_response(rss((1, day(1))))

    db_client.post(f"/api/feeds/{feed_id}/poll")
    run_jobs("poll_feed")

    feed = _feed(db_client, feed_id)
    assert (feed["status"], feed["error_code"], feed["last_new_items"]) == ("active", None, 1)


def test_transient_failure_is_retried(
    db_client: TestClient, db_session: Session, routes: Routes, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    routes[FEED] = httpx2.Response(503)
    feed_id = _register(db_client, case.id)["feed"]["id"]

    run_jobs("poll_feed")

    retrying = _feed(db_client, feed_id)
    assert (retrying["status"], retrying["error_code"]) == ("active", "http_503")
    assert retrying["latest_job"]["status"] == "queued"
    routes[FEED] = feed_response(rss((1, day(1))))
    _make_due(db_session)
    run_jobs("poll_feed")
    assert _feed(db_client, feed_id)["error_code"] is None


def test_robots_txt_applies_to_feeds(
    db_client: TestClient, db_session: Session, routes: Routes, run_jobs: Callable[..., int]
) -> None:
    case = make_case(db_session)
    routes[ROBOTS] = httpx2.Response(
        200, headers={"content-type": "text/plain"}, content=b"User-agent: *\nDisallow: /rss/\n"
    )
    feed_id = _register(db_client, case.id)["feed"]["id"]

    run_jobs("poll_feed")

    assert _feed(db_client, feed_id)["error_code"] == "blocked_by_robots"
    assert [str(r.url) for r in routes.requests] == [ROBOTS]


def test_logs_do_not_contain_feed_or_article_urls(
    db_client: TestClient,
    db_session: Session,
    routes: Routes,
    run_jobs: Callable[..., int],
    caplog: pytest.LogCaptureFixture,
) -> None:
    case = make_case(db_session)
    routes[FEED + "?token=rahasia"] = feed_response(rss((1, day(1))))
    db_client.post(f"/api/cases/{case.id}/feeds", json={"url": FEED + "?token=rahasia"})

    with caplog.at_level("DEBUG"):
        run_jobs()

    text = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    assert "rahasia" not in text
    assert "/rss/nasional.xml" not in text
    assert "/berita/" not in text
    assert [s.status for s in _sources(db_session)] == ["captured"]
