"""Read-only source and document endpoints (Milestone 2A)."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.jobs import queue
from app.jobs.models import JobKind
from app.storage.blobs import LocalBlobStore
from tests.factories import make_case, make_document, make_source


def test_list_is_empty_for_a_new_case(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    body = db_client.get(f"/api/cases/{case.id}/sources").json()

    assert body == {"items": [], "total": 0, "limit": 50, "offset": 0}


def test_list_unknown_case_is_404(db_client: TestClient) -> None:
    response = db_client.get(f"/api/cases/{uuid.uuid4()}/sources")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "case_not_found"


def test_list_shows_newest_first_with_latest_parse_status(
    db_client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)
    old = make_source(db_session, case.id, title="old", status="captured")
    make_source(db_session, case.id, title="new")
    now = datetime.now(UTC)
    make_document(db_session, old, parse_status="failed", captured_at=now - timedelta(days=1))
    make_document(db_session, old, body=b"v2", parse_status="parsed", captured_at=now)
    other_case = make_case(db_session)
    make_source(db_session, other_case.id)

    items = db_client.get(f"/api/cases/{case.id}/sources").json()["items"]

    assert [i["title"] for i in items] == ["new", "old"]
    assert items[0]["latest_parse_status"] is None and items[0]["document_count"] == 0
    assert items[1]["latest_parse_status"] == "parsed" and items[1]["document_count"] == 2


def test_list_filters_by_status_and_type_and_pages(
    db_client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)
    make_source(db_session, case.id, status="failed", error_code="http_404")
    make_source(db_session, case.id, status="captured")
    make_source(
        db_session,
        case.id,
        source_type="upload",
        retrieval_method="upload",
        submitted_url=None,
        canonical_url=None,
        original_filename="report.pdf",
        status="captured",
    )
    url = f"/api/cases/{case.id}/sources"

    failed = db_client.get(url, params={"status": "failed"}).json()
    assert [i["error_code"] for i in failed["items"]] == ["http_404"]
    uploads = db_client.get(url, params={"source_type": "upload"}).json()
    assert [i["original_filename"] for i in uploads["items"]] == ["report.pdf"]
    page = db_client.get(url, params={"limit": 2, "offset": 2}).json()
    assert (len(page["items"]), page["total"]) == (1, 3)
    assert db_client.get(url, params={"status": "deleted"}).status_code == 422


def test_detail_shows_provenance_documents_and_latest_job(
    db_client: TestClient, db_session: Session, blobs: LocalBlobStore
) -> None:
    case = make_case(db_session)
    source = make_source(
        db_session,
        case.id,
        submitted_url="https://Example.org/a?utm_source=x",
        canonical_url="https://example.org/a",
        final_url="https://example.org/a/",
        source_name="Example News",
        author="A. Writer",
        published_at_raw="Tue, 10 Nov 2026 08:00:00 +0700",
        status="captured",
    )
    stored = make_document(db_session, source, body=b"<p>kept</p>", blobs=blobs, http_status=200)
    missing = make_document(db_session, source, body=b"<p>gone</p>")  # bytes never stored
    queue.enqueue(db_session, JobKind.FETCH_SOURCE, case_id=case.id, source_id=source.id)
    db_session.commit()

    body = db_client.get(f"/api/sources/{source.id}").json()

    assert body["canonical_url"] == "https://example.org/a"
    assert body["final_url"] == "https://example.org/a/"
    assert body["source_name"] == "Example News"
    assert body["published_at_raw"] == "Tue, 10 Nov 2026 08:00:00 +0700"
    docs = {d["id"]: d for d in body["documents"]}
    assert docs[str(stored.id)]["blob_available"] is True
    assert docs[str(stored.id)]["http_status"] == 200
    assert docs[str(missing.id)]["blob_available"] is False
    assert "extracted_text" not in docs[str(stored.id)]
    assert body["latest_job"]["status"] == "queued"
    assert body["latest_job"]["kind"] == "fetch_source"


def test_detail_unknown_source_is_404(db_client: TestClient) -> None:
    response = db_client.get(f"/api/sources/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "source_not_found"


def test_document_text_is_returned_with_its_length(
    db_client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)
    source = make_source(db_session, case.id)
    text = "Halaman satu\fHalaman dua — ✓"
    document = make_document(db_session, source, parse_status="parsed", extracted_text=text)

    body = db_client.get(f"/api/documents/{document.id}/text").json()

    assert body == {
        "document_id": str(document.id),
        "parse_status": "parsed",
        "char_count": len(text),
        "text": text,
    }
    listed = db_client.get(f"/api/sources/{source.id}").json()["documents"][0]
    assert listed["text_char_count"] == len(text)


def test_document_without_text_returns_null(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    document = make_document(db_session, make_source(db_session, case.id))

    body = db_client.get(f"/api/documents/{document.id}/text").json()

    assert (body["text"], body["char_count"], body["parse_status"]) == (None, 0, "pending")


def test_document_text_unknown_is_404(db_client: TestClient) -> None:
    response = db_client.get(f"/api/documents/{uuid.uuid4()}/text")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "document_not_found"
