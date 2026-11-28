"""GDELT news search: request building, parsing, errors, and the background job with its
long back-off and deferral (OSINT_DESIGN.md §1.1, §1.4, §5, §14). Mocked GDELT."""

import json
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import CLIENT_HEADER
from app.discovery.contract import ProviderError
from app.discovery.jobs import DiscoverSearchHandler
from app.discovery.limiter import ProviderLimiter
from app.discovery.models import DiscoverySearch
from app.discovery.providers.gdelt import (
    COOL_DOWN_S,
    MAX_ATTEMPTS,
    GdeltAdapter,
    build_url,
    parse_articles,
    seen_at,
)
from app.discovery.registry import ProviderRegistry
from app.jobs.models import IngestionJob
from app.jobs.worker import Worker
from app.main import create_app
from app.sources.models import Source
from tests.conftest import BASE_URL
from tests.factories import make_case
from tests.rdap_mock import rdap_fetcher

API_HOST = "api.gdeltproject.org"

ARTICLES = {
    "articles": [
        {
            "url": "https://news.example.co.id/banjir-jakarta?utm_source=gdelt",
            "url_mobile": "",
            "title": "Banjir  Jakarta meluas",
            "seendate": "20261124T063000Z",
            "socialimage": "https://news.example.co.id/img.jpg",
            "domain": "news.example.co.id",
            "language": "Indonesian",
            "sourcecountry": "Indonesia",
        },
        {  # the same article with another tracking parameter
            "url": "https://news.example.co.id/banjir-jakarta?utm_medium=x",
            "title": "Banjir Jakarta meluas",
            "seendate": "20261124T063000Z",
            "domain": "news.example.co.id",
        },
        {"url": "http://127.0.0.1/internal", "title": "private", "domain": "x"},
        {"url": "javascript:alert(1)", "title": "script"},
        {"url": "https://world.example.org/flood", "title": "Flood relief", "seendate": "bad"},
        "not a dict",
    ]
}


class GdeltApi:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.reply: Callable[[httpx2.Request], httpx2.Response] = lambda _r: self.json(ARTICLES)

    @staticmethod
    def json(body: object) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "application/json; charset=utf-8"},
            content=json.dumps(body).encode(),
        )

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/robots.txt":
            return httpx2.Response(404)
        if request.url.host != API_HOST:
            return httpx2.Response(404)
        self.requests.append(request)
        return self.reply(request)


def adapter_for(api: GdeltApi, limiter: ProviderLimiter | None = None) -> GdeltAdapter:
    return GdeltAdapter(
        rdap_fetcher(api), limiter or ProviderLimiter("GDELT", 0.0, sleep=lambda _s: None)
    )


# --- request and parsing ---------------------------------------------------------------


def test_the_request_carries_filters_as_gdelt_operators() -> None:
    url = build_url(
        "flood relief",
        {
            "timespan": "3d",
            "language": "indonesian",
            "country": "indonesia",
            "max_records": 100,
            "sort": "relevance",
        },
    )
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", API_HOST, "/api/v2/doc/doc")
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert q == {
        "query": "flood relief sourcelang:indonesian sourcecountry:indonesia",
        "mode": "artlist",
        "format": "json",
        "maxrecords": "100",
        "timespan": "3d",
        "sort": "hybridrel",
    }
    defaults = {k: v[0] for k, v in parse_qs(urlsplit(build_url("x y", {})).query).items()}
    assert (defaults["query"], defaults["timespan"], defaults["maxrecords"], defaults["sort"]) == (
        "x y",
        "7d",
        "50",
        "datedesc",
    )


def test_articles_are_parsed_deduplicated_and_filtered() -> None:
    items = parse_articles(ARTICLES)
    assert [i.url for i in items] == [
        "https://news.example.co.id/banjir-jakarta",
        "https://world.example.org/flood",
    ]
    first = items[0]
    assert first.external_id == first.url
    assert first.title == "Banjir Jakarta meluas"
    assert first.details == {
        "domain": "news.example.co.id",
        "language": "Indonesian",
        "sourcecountry": "Indonesia",
        "seen_by_gdelt": "2026-11-24T06:30:00Z",
    }
    assert "socialimage" not in json.dumps(first.details)
    assert "seen_by_gdelt" not in items[1].details  # an unreadable seendate is left out


@pytest.mark.parametrize("data", [{}, None, {"articles": []}])
def test_no_results(data: object) -> None:
    assert parse_articles(data) == []


@pytest.mark.parametrize("data", [["a"], {"articles": "x"}])
def test_unexpected_answers(data: object) -> None:
    with pytest.raises(ProviderError) as exc:
        parse_articles(data)
    assert exc.value.code == "provider_response_invalid"


def test_seen_at() -> None:
    assert seen_at("20261124T063000Z") == "2026-11-24T06:30:00Z"
    assert seen_at("2026-11-24") is None and seen_at(None) is None


# --- the adapter over the mock -------------------------------------------------------------


def test_search_returns_articles() -> None:
    api = GdeltApi()
    items = adapter_for(api).search("flood", {"timespan": "1d"})
    assert len(items) == 2
    assert api.requests[0].url.params["timespan"] == "1d"


def test_gdelt_error_text_with_status_200_is_a_rejected_query() -> None:
    api = GdeltApi()
    api.reply = lambda _r: httpx2.Response(
        200,
        headers={"content-type": "text/html; charset=utf-8"},
        content=b"Your query was too short or too long. <b>x</b>",
    )
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("a", {})
    assert (exc.value.code, exc.value.transient) == ("provider_query_rejected", False)
    assert exc.value.detail == "Your query was too short or too long. x"


def test_an_empty_object_is_no_results() -> None:
    api = GdeltApi()
    api.reply = lambda _r: GdeltApi.json({})
    assert adapter_for(api).search("zqxjv korpusspike", {}) == []


def test_429_without_retry_after_cools_down_for_five_minutes() -> None:
    api = GdeltApi()
    api.reply = lambda _r: httpx2.Response(
        429, content=b"Please limit requests to one every 5 seconds"
    )
    adapter = adapter_for(api)
    with pytest.raises(ProviderError) as exc:
        adapter.search("flood", {})
    assert (exc.value.code, exc.value.transient, exc.value.sent) == (
        "provider_rate_limited",
        True,
        True,
    )
    assert adapter.cooling_down_for() == pytest.approx(COOL_DOWN_S, abs=2)
    # The next search is held back by Korpus itself: nothing is sent.
    with pytest.raises(ProviderError) as exc:
        adapter.search("flood", {})
    assert (exc.value.code, exc.value.sent) == ("provider_rate_limited", False)
    assert len(api.requests) == 1


def test_connection_failure_is_transient() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectTimeout("timed out", request=request)

    api = GdeltApi()
    api.reply = refuse
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("flood", {})
    assert (exc.value.code, exc.value.transient) == ("provider_timeout", True)


def test_gdelt_is_not_a_collector() -> None:
    """Added GDELT articles are fetched as pages, never by the adapter."""
    registry = ProviderRegistry([adapter_for(GdeltApi())])
    assert registry.collectors() == {}


# --- the background job --------------------------------------------------------------------


@pytest.fixture
def api() -> GdeltApi:
    return GdeltApi()


@pytest.fixture
def limiter() -> ProviderLimiter:
    return ProviderLimiter("GDELT", 0.0, sleep=lambda _s: None)


@pytest.fixture
def registry(api: GdeltApi, limiter: ProviderLimiter) -> ProviderRegistry:
    return ProviderRegistry([adapter_for(api, limiter)])


@pytest.fixture
def client(
    db_settings: Settings, clean_db: object, registry: ProviderRegistry
) -> Iterator[TestClient]:
    app = create_app(db_settings)
    app.state.providers = registry
    with TestClient(app, base_url=BASE_URL, headers={CLIENT_HEADER: "test"}) as c:
        yield c


@pytest.fixture
def run_job(
    registry: ProviderRegistry, session_factory: sessionmaker[Session]
) -> Callable[[], bool]:
    worker = Worker(
        session_factory, {"discover_search": DiscoverSearchHandler(registry)}, threads=0
    )
    return worker.run_once


def queue_search(
    client: TestClient, case_id: uuid.UUID, query: str = "flood jakarta", **params: object
) -> dict:
    response = client.post(
        f"/api/cases/{case_id}/discovery/searches",
        json={"provider": "gdelt", "query": query, "params": params},
    )
    assert response.status_code == 201, response.text
    return response.json()


def job_of(session: Session, search_id: str) -> IngestionJob:
    session.expire_all()
    job = session.scalars(
        select(IngestionJob).where(IngestionJob.discovery_search_id == uuid.UUID(search_id))
    ).one()
    return job


def make_due(session: Session) -> None:
    session.execute(
        update(IngestionJob)
        .where(IngestionJob.status == "queued")
        .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    session.commit()


def test_a_search_is_queued_then_answered_in_the_background(
    client: TestClient, db_session: Session, run_job: Callable[[], bool], api: GdeltApi
) -> None:
    case = make_case(db_session)
    queued = queue_search(client, case.id, timespan="3d", language="indonesian")
    assert (queued["status"], queued["started_at"], queued["results"]) == ("queued", None, [])
    assert queued["params"] == {
        "timespan": "3d",
        "language": "indonesian",
        "country": "any",
        "max_records": 50,
        "sort": "date",
    }
    assert api.requests == []  # nothing sent inside the request
    job = job_of(db_session, queued["id"])
    assert (job.kind, job.max_attempts) == ("discover_search", MAX_ATTEMPTS)

    assert run_job()
    done = client.get(f"/api/discovery/searches/{queued['id']}").json()
    assert (done["status"], done["result_count"], done["attempts"]) == ("succeeded", 2, 1)
    assert done["next_attempt_at"] is None
    assert done["results"][0]["details"]["seen_by_gdelt"] == "2026-11-24T06:30:00Z"
    assert api.requests[0].url.params["query"] == "flood jakarta sourcelang:indonesian"


def test_a_refused_search_waits_five_minutes_and_says_so(
    client: TestClient, db_session: Session, run_job: Callable[[], bool], api: GdeltApi
) -> None:
    api.reply = lambda _r: httpx2.Response(429, content=b"Please limit requests")
    case = make_case(db_session)
    queued = queue_search(client, case.id)
    before = datetime.now(UTC)
    assert run_job()

    waiting = client.get(f"/api/discovery/searches/{queued['id']}").json()
    assert (waiting["status"], waiting["error_code"], waiting["attempts"]) == (
        "queued",
        "provider_rate_limited",
        1,
    )
    next_at = datetime.fromisoformat(waiting["next_attempt_at"])
    assert timedelta(minutes=4, seconds=50) < next_at - before < timedelta(minutes=5, seconds=30)


def test_waiting_for_the_cool_down_does_not_use_an_attempt(
    client: TestClient,
    db_session: Session,
    run_job: Callable[[], bool],
    api: GdeltApi,
    limiter: ProviderLimiter,
) -> None:
    limiter.cool_down(240)  # an earlier search was refused a minute ago
    case = make_case(db_session)
    queued = queue_search(client, case.id)
    assert run_job()

    job = job_of(db_session, queued["id"])
    assert (job.status, job.attempts) == ("queued", 0)  # the attempt was given back
    assert job.next_attempt_at - datetime.now(UTC) > timedelta(minutes=3)
    assert api.requests == []
    search = client.get(f"/api/discovery/searches/{queued['id']}").json()
    assert (search["status"], search["error_code"]) == ("queued", "provider_rate_limited")


def test_the_search_fails_after_the_last_attempt(
    client: TestClient,
    db_session: Session,
    run_job: Callable[[], bool],
    api: GdeltApi,
    limiter: ProviderLimiter,
) -> None:
    api.reply = lambda _r: httpx2.Response(429, content=b"Please limit requests")
    case = make_case(db_session)
    queued = queue_search(client, case.id)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        limiter.cool_down(0)  # pretend the pause has passed
        limiter._next_at = float("-inf")  # noqa: SLF001 (test shortcut)
        make_due(db_session)
        assert run_job()
        assert job_of(db_session, queued["id"]).attempts == attempt
    failed = client.get(f"/api/discovery/searches/{queued['id']}").json()
    assert (failed["status"], failed["error_code"]) == ("failed", "provider_rate_limited")
    assert failed["finished_at"] is not None
    assert len(api.requests) == MAX_ATTEMPTS


def test_every_try_is_logged_for_the_progress_view(
    client: TestClient,
    db_session: Session,
    run_job: Callable[[], bool],
    api: GdeltApi,
    limiter: ProviderLimiter,
) -> None:
    case = make_case(db_session)
    queued = queue_search(client, case.id)
    assert queued["attempt_log"] == []
    url = f"/api/discovery/searches/{queued['id']}"

    # Try 1: GDELT refuses.
    api.reply = lambda _r: httpx2.Response(429, content=b"Please limit requests")
    assert run_job()
    (first,) = client.get(url).json()["attempt_log"]
    assert (first["attempt"], first["outcome"], first["code"]) == (
        1,
        "failed",
        "provider_rate_limited",
    )
    retry_at = datetime.fromisoformat(first["retry_at"])
    assert (
        timedelta(minutes=4, seconds=50)
        < retry_at - datetime.fromisoformat(first["finished_at"])
        < timedelta(minutes=5, seconds=30)
    )

    # Try 2 comes while Korpus still pauses GDELT: held back, not counted, not sent.
    make_due(db_session)
    sent = len(api.requests)
    assert run_job()
    held = client.get(url).json()["attempt_log"][-1]
    assert (held["attempt"], held["outcome"], held["code"]) == (2, "held", "provider_rate_limited")
    assert datetime.fromisoformat(held["until"]) > datetime.now(UTC)
    assert len(api.requests) == sent

    # Try 2 again after the pause: answered. While GDELT is asked, the try shows as running.
    limiter.cool_down(0)
    limiter._next_at = float("-inf")  # noqa: SLF001 (test shortcut)
    make_due(db_session)
    seen_while_asking: list[dict] = []

    def reply(request: httpx2.Request) -> httpx2.Response:
        seen_while_asking.append(client.get(url).json())
        return GdeltApi.json(ARTICLES)

    api.reply = reply
    assert run_job()
    (during,) = seen_while_asking
    assert during["status"] == "running"
    assert during["attempt_log"][-1]["outcome"] == "running"
    assert during["attempt_log"][-1]["finished_at"] is None

    done = client.get(url).json()
    assert [(e["attempt"], e["outcome"]) for e in done["attempt_log"]] == [
        (1, "failed"),
        (2, "held"),
        (2, "answered"),
    ]
    assert done["attempt_log"][-1]["result_count"] == done["result_count"] == 2
    assert "flood" not in str(done["attempt_log"])  # the query text is not in the log


def test_a_rejected_query_fails_at_once(
    client: TestClient, db_session: Session, run_job: Callable[[], bool], api: GdeltApi
) -> None:
    api.reply = lambda _r: httpx2.Response(
        200, headers={"content-type": "text/html"}, content=b"Invalid/Unsupported Language."
    )
    case = make_case(db_session)
    queued = queue_search(client, case.id)
    assert run_job()
    failed = client.get(f"/api/discovery/searches/{queued['id']}").json()
    assert (failed["status"], failed["error_code"], failed["error_detail"]) == (
        "failed",
        "provider_query_rejected",
        "Invalid/Unsupported Language.",
    )
    assert job_of(db_session, queued["id"]).status == "failed"


def test_a_search_queued_before_archiving_does_not_run(
    client: TestClient, db_session: Session, run_job: Callable[[], bool], api: GdeltApi
) -> None:
    case = make_case(db_session)
    queued = queue_search(client, case.id)
    assert client.post(f"/api/cases/{case.id}/archive").status_code == 200
    assert run_job()
    failed = client.get(f"/api/discovery/searches/{queued['id']}").json()
    assert (failed["status"], failed["error_code"]) == ("failed", "case_archived")
    assert api.requests == []


@pytest.mark.parametrize(
    "params",
    [
        {"timespan": "90d"},
        {"language": "fr"},
        {"country": "france"},
        {"max_records": 500},
        {"x": 1},
    ],
)
def test_invalid_parameters_are_refused(
    client: TestClient, db_session: Session, params: dict
) -> None:
    case = make_case(db_session)
    response = client.post(
        f"/api/cases/{case.id}/discovery/searches",
        json={"provider": "gdelt", "query": "flood", "params": params},
    )
    assert response.status_code == 422
    assert db_session.scalar(select(DiscoverySearch.id)) is None


def test_an_added_article_is_a_news_source_fetched_as_a_page(
    client: TestClient, db_session: Session, run_job: Callable[[], bool]
) -> None:
    case = make_case(db_session)
    queued = queue_search(client, case.id)
    run_job()
    result = client.get(f"/api/discovery/searches/{queued['id']}").json()["results"][0]
    added = client.post(f"/api/discovery/results/{result['id']}/add")
    assert added.status_code == 202, added.text
    source = added.json()["source"]
    assert (source["source_type"], source["retrieval_method"], source["adapter"]) == (
        "news_article",
        "gdelt_api",
        "gdelt/0.1",
    )
    assert source["canonical_url"] == "https://news.example.co.id/banjir-jakarta"
    assert source["source_name"] == "news.example.co.id"
    assert source["title"] == "Banjir Jakarta meluas"
    assert source["published_at"] is None  # GDELT's seendate is not a publication date
    stored = db_session.get(Source, uuid.UUID(source["id"]))
    assert stored is not None
    kinds = db_session.scalars(
        select(IngestionJob.kind).where(IngestionJob.source_id == stored.id)
    ).all()
    assert kinds == ["fetch_source"]
