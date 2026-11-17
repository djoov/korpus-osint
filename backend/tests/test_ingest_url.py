"""Manual URL ingestion end to end: API → job → worker → fetch (mocked) → storage → text."""

import hashlib
import uuid
from collections.abc import Callable

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.handlers import FetchSourceHandler
from app.ingestion.robots import RobotsCache
from app.jobs.models import IngestionJob
from app.jobs.worker import Worker
from app.storage.blobs import LocalBlobStore
from tests.factories import make_case
from tests.http_mock import ARTICLE_HTML, Routes, html, make_fetcher
from tests.indexing_stub import SkipIndexing

URL = "https://news.example.org/berita/anggaran-banjir"
ROBOTS = "https://news.example.org/robots.txt"


@pytest.fixture
def routes() -> Routes:
    return Routes({URL: html(), ROBOTS: httpx2.Response(404)})


@pytest.fixture
def run_jobs(
    routes: Routes, session_factory: sessionmaker[Session], blobs: LocalBlobStore
) -> Callable[[], int]:
    """Processes every due job with a worker whose fetcher talks to `routes`."""
    fetcher = make_fetcher(routes)
    fetcher.robots = RobotsCache(fetcher)
    worker = Worker(
        session_factory,
        {"fetch_source": FetchSourceHandler(fetcher, blobs), "index_document": SkipIndexing()},
        threads=0,
    )

    def run() -> int:
        n = 0
        while worker.run_once():
            n += 1
        return n

    return run


def _submit(client: TestClient, case_id: uuid.UUID, url: str = URL) -> dict:
    return client.post(f"/api/cases/{case_id}/sources", json={"url": url}).json()


def _make_due(session: Session) -> None:
    session.execute(
        update(IngestionJob)
        .where(IngestionJob.status == "queued")
        .values(next_attempt_at=func.now() - func.make_interval(0, 0, 0, 0, 0, 0, 1))
    )
    session.commit()


# --- submission -------------------------------------------------------------------


def test_submit_queues_a_fetch(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = db_client.post(f"/api/cases/{case.id}/sources", json={"url": URL})

    assert response.status_code == 202
    body = response.json()
    assert body["duplicate"] is False
    source = body["source"]
    assert source["status"] == "pending"
    assert source["source_type"] == "web_page"
    assert source["retrieval_method"] == "manual_url"
    assert source["submitted_url"] == URL
    assert source["canonical_url"] == URL
    assert source["latest_job"]["status"] == "queued"
    listed = db_client.get(f"/api/cases/{case.id}/sources").json()
    assert [s["id"] for s in listed["items"]] == [source["id"]]


def test_same_url_in_another_form_is_a_duplicate(
    db_client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)
    first = _submit(db_client, case.id)

    response = db_client.post(
        f"/api/cases/{case.id}/sources",
        json={"url": "HTTPS://News.Example.org/berita/anggaran-banjir?utm_source=wa#top"},
    )

    assert response.status_code == 200
    assert response.json()["duplicate"] is True
    assert response.json()["source"]["id"] == first["source"]["id"]
    assert db_session.scalar(select(func.count()).select_from(IngestionJob)) == 1


def test_same_url_in_another_case_is_independent(
    db_client: TestClient, db_session: Session
) -> None:
    a, b = make_case(db_session), make_case(db_session)

    assert _submit(db_client, a.id)["source"]["id"] != _submit(db_client, b.id)["source"]["id"]


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://news.example.org/x", "scheme"),
        ("http://127.0.0.1:80/", "host"),
        ("http://169.254.169.254/latest/meta-data/", "host"),
        ("http://localhost/", "host"),
        ("https://news.example.org:8443/", "port"),
        ("https://admin:pw@news.example.org/", "credentials"),
    ],
)
def test_forbidden_urls_are_rejected_with_a_reason(
    db_client: TestClient, db_session: Session, url: str, reason: str
) -> None:
    case = make_case(db_session)

    response = db_client.post(f"/api/cases/{case.id}/sources", json={"url": url})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "url_not_allowed"
    assert response.json()["error"]["details"] == {"reason": reason}
    assert db_session.scalar(select(func.count()).select_from(IngestionJob)) == 0


def test_archived_and_unknown_cases(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session, status="archived", archived_at=func.now())

    archived = db_client.post(f"/api/cases/{case.id}/sources", json={"url": URL})
    unknown = db_client.post(f"/api/cases/{uuid.uuid4()}/sources", json={"url": URL})

    assert (archived.status_code, archived.json()["error"]["code"]) == (409, "case_archived")
    assert (unknown.status_code, unknown.json()["error"]["code"]) == (404, "case_not_found")


def test_submission_rejects_extra_fields(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = db_client.post(
        f"/api/cases/{case.id}/sources", json={"url": URL, "source_type": "upload"}
    )

    assert response.status_code == 422


# --- worker -----------------------------------------------------------------------


def test_worker_captures_page_text_and_provenance(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    assert run_jobs() == 2  # fetch_source, then the index_document it queued

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert source["status"] == "captured"
    assert source["documents"][0]["index_status"] == "indexing"  # the stub leaves it queued
    assert source["error_code"] is None
    assert source["final_url"] == URL
    assert source["title"] and "Anggaran banjir 2025" in source["title"]
    assert source["author"] == "Rina Wartawan"
    assert source["source_name"] == "Kabar Contoh"
    assert source["published_at_raw"] == "2026-11-09"
    assert source["first_collected_at"] is not None
    assert source["latest_job"]["status"] == "succeeded"
    [doc] = source["documents"]
    assert (doc["http_status"], doc["content_type"], doc["parse_status"]) == (
        200,
        "text/html",
        "parsed",
    )
    assert doc["content_sha256"] == hashlib.sha256(ARTICLE_HTML.encode()).hexdigest()
    assert doc["blob_available"] is True
    assert doc["parser"].startswith("trafilatura/")
    text = db_client.get(f"/api/documents/{doc['id']}/text").json()["text"]
    assert "selisih antara anggaran yang disetujui" in text
    assert "alert(" not in text
    assert [str(r.url) for r in routes.requests] == [ROBOTS, URL]


def test_plain_text_url(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    routes[URL] = httpx2.Response(
        200,
        headers={"content-type": "text/plain; charset=utf-8"},
        content=b"Siaran pers.\r\nIsi.",
    )
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    run_jobs()

    doc = db_client.get(f"/api/sources/{source_id}").json()["documents"][0]
    assert (doc["content_type"], doc["parser"]) == ("text/plain", "text/1")
    assert db_client.get(f"/api/documents/{doc['id']}/text").json()["text"] == "Siaran pers.\nIsi."


def test_pdf_url_is_stored_and_handed_to_the_parse_job(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    routes[URL] = httpx2.Response(
        200, headers={"content-type": "application/pdf"}, content=b"%PDF-1.7 x"
    )
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    run_jobs()  # this worker has no parse handler; test_upload.py covers parsing

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert source["status"] == "captured"
    assert source["documents"][0]["content_type"] == "application/pdf"
    assert source["latest_job"]["kind"] == "parse_document"


def test_permanent_failure_then_retry(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    routes[URL] = html(status=404)
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    run_jobs()

    failed = db_client.get(f"/api/sources/{source_id}").json()
    assert (failed["status"], failed["error_code"]) == ("failed", "http_404")
    assert failed["latest_job"]["status"] == "failed"
    assert failed["documents"] == []

    routes[URL] = html()
    retried = db_client.post(f"/api/sources/{source_id}/retry")
    assert retried.status_code == 202
    assert (retried.json()["status"], retried.json()["error_code"]) == ("pending", None)
    run_jobs()
    assert db_client.get(f"/api/sources/{source_id}").json()["status"] == "captured"


def test_transient_failure_stays_pending_and_is_retried_later(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    def timeout(_request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow")

    routes[URL] = timeout
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    assert run_jobs() == 1  # one attempt; the retry is scheduled 30 s later

    waiting = db_client.get(f"/api/sources/{source_id}").json()
    assert (waiting["status"], waiting["error_code"]) == ("pending", "timeout")
    assert waiting["latest_job"]["status"] == "queued"
    assert waiting["latest_job"]["attempts"] == 1

    routes[URL] = html()
    _make_due(db_session)
    run_jobs()
    done = db_client.get(f"/api/sources/{source_id}").json()
    assert (done["status"], done["error_code"]) == ("captured", None)
    fetch = db_session.scalars(
        select(IngestionJob).where(IngestionJob.kind == "fetch_source")
    ).one()
    db_session.refresh(fetch)
    assert (fetch.status, fetch.attempts) == ("succeeded", 2)


def test_robots_disallow_fails_without_fetching_the_page(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    routes[ROBOTS] = httpx2.Response(
        200, headers={"content-type": "text/plain"}, content=b"User-agent: *\nDisallow: /berita/"
    )
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    run_jobs()

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert (source["status"], source["error_code"]) == ("failed", "blocked_by_robots")
    assert URL not in [str(r.url) for r in routes.requests]


def test_refetch_adds_a_capture_and_keeps_the_first(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]
    run_jobs()
    routes[URL] = html(ARTICLE_HTML.replace("pekan depan", "besok pagi"))

    response = db_client.post(f"/api/sources/{source_id}/refetch")
    assert response.status_code == 202
    again = db_client.post(f"/api/sources/{source_id}/refetch")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "capture_in_progress")
    run_jobs()

    docs = db_client.get(f"/api/sources/{source_id}").json()["documents"]
    assert len(docs) == 2
    assert docs[0]["content_sha256"] != docs[1]["content_sha256"]  # the page changed


def test_failed_refetch_keeps_the_source_captured(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]
    run_jobs()
    routes[URL] = html(status=410)

    db_client.post(f"/api/sources/{source_id}/refetch")
    run_jobs()

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert (source["status"], source["error_code"]) == ("captured", "http_410")
    assert len(source["documents"]) == 1


def test_retry_and_refetch_preconditions(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int]
) -> None:
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    queued = db_client.post(f"/api/sources/{source_id}/retry")
    assert queued.json()["error"]["code"] == "capture_in_progress"
    run_jobs()

    retry_ok_source = db_client.post(f"/api/sources/{source_id}/retry")
    assert (retry_ok_source.status_code, retry_ok_source.json()["error"]["code"]) == (
        409,
        "source_not_failed",
    )
    assert db_client.post(f"/api/sources/{uuid.uuid4()}/retry").status_code == 404

    db_client.post(f"/api/cases/{case.id}/archive")
    archived = db_client.post(f"/api/sources/{source_id}/refetch")
    assert archived.json()["error"]["code"] == "case_archived"


def test_host_resolving_to_a_private_address_fails_permanently(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    # Found in the live check with 127.0.0.1.nip.io: blocked at connect time while
    # fetching robots.txt; must fail once with blocked_address, not retry.
    from app.ingestion.fetcher import AddressBlocked

    def blocked(_request: httpx2.Request) -> httpx2.Response:
        raise AddressBlocked("news.example.org")

    routes[ROBOTS] = blocked
    case = make_case(db_session)
    source_id = _submit(db_client, case.id)["source"]["id"]

    assert run_jobs() == 1

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert (source["status"], source["error_code"]) == ("failed", "blocked_address")
    assert source["latest_job"]["status"] == "failed"
    assert URL not in [str(r.url) for r in routes.requests]
