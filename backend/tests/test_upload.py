"""Uploads end to end: API → storage → parse_document job → extracted text.

Also covers PDFs reached by URL, which use the same parse job.
"""

import uuid
from collections.abc import Callable, Iterator

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import CLIENT_HEADER
from app.ingestion.handlers import FetchSourceHandler, ParseDocumentHandler
from app.ingestion.robots import RobotsCache
from app.jobs.models import IngestionJob
from app.jobs.worker import Worker
from app.main import create_app
from app.sources.models import Document, Source
from app.storage.blobs import LocalBlobStore
from tests.conftest import BASE_URL
from tests.factories import make_case, make_document, make_source
from tests.http_mock import Routes, make_fetcher
from tests.indexing_stub import SkipIndexing
from tests.pdf_builder import make_pdf

PDF_BYTES = make_pdf(
    [["Laporan audit dana banjir 2025", "Selisih anggaran tiga kecamatan"], ["Lampiran"]],
    title="Laporan Audit Banjir",
    author="Inspektorat Daerah",
)
TEXT_BYTES = b"Siaran pers\r\nDinas menjawab temuan audit.\n"


@pytest.fixture
def routes() -> Routes:
    return Routes()


@pytest.fixture
def run_jobs(
    routes: Routes, session_factory: sessionmaker[Session], blobs: LocalBlobStore
) -> Callable[[], int]:
    fetcher = make_fetcher(routes)
    fetcher.robots = RobotsCache(fetcher)
    worker = Worker(
        session_factory,
        {
            "fetch_source": FetchSourceHandler(fetcher, blobs),
            "parse_document": ParseDocumentHandler(blobs),
            "index_document": SkipIndexing(),
        },
        threads=0,
    )

    def run() -> int:
        n = 0
        while worker.run_once():
            n += 1
        return n

    return run


def _upload(
    client: TestClient,
    case_id: uuid.UUID,
    data: bytes = PDF_BYTES,
    filename: str = "laporan-audit.pdf",
    content_type: str = "application/pdf",
) -> httpx2.Response:
    return client.post(
        f"/api/cases/{case_id}/uploads", files={"file": (filename, data, content_type)}
    )


# --- upload -------------------------------------------------------------------------


def test_pdf_upload_is_captured_and_queued(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = _upload(db_client, case.id)

    assert response.status_code == 201
    body = response.json()
    assert body["duplicate"] is False
    source = body["source"]
    assert source["source_type"] == "upload"
    assert source["retrieval_method"] == "upload"
    assert source["original_filename"] == "laporan-audit.pdf"
    assert source["submitted_url"] is None
    assert source["status"] == "captured"
    assert source["first_collected_at"] is not None
    [doc] = source["documents"]
    assert doc["content_type"] == "application/pdf"
    assert doc["byte_size"] == len(PDF_BYTES)
    assert doc["http_status"] is None
    assert doc["parse_status"] == "pending"
    assert doc["blob_available"] is True
    assert source["latest_job"]["kind"] == "parse_document"
    assert source["latest_job"]["status"] == "queued"


def test_pdf_upload_is_parsed_with_pages_and_metadata(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int]
) -> None:
    case = make_case(db_session)
    source_id = _upload(db_client, case.id).json()["source"]["id"]

    assert run_jobs() == 2  # parse_document, then the index_document it queued

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert source["title"] == "Laporan Audit Banjir"
    assert source["author"] == "Inspektorat Daerah"
    assert source["published_at"] is None
    assert source["latest_job"]["status"] == "succeeded"
    [doc] = source["documents"]
    assert doc["parse_status"] == "parsed"
    assert doc["parser"].startswith("pypdfium2/")
    assert doc["page_count"] == 2
    text = db_client.get(f"/api/documents/{doc['id']}/text").json()["text"]
    assert text == "Laporan audit dana banjir 2025\nSelisih anggaran tiga kecamatan\fLampiran"


def test_text_upload_is_parsed(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int]
) -> None:
    case = make_case(db_session)
    response = _upload(db_client, case.id, TEXT_BYTES, "rilis.txt", "text/plain")
    assert response.status_code == 201
    source_id = response.json()["source"]["id"]

    run_jobs()

    [doc] = db_client.get(f"/api/sources/{source_id}").json()["documents"]
    assert (doc["content_type"], doc["parse_status"]) == ("text/plain", "parsed")
    text = db_client.get(f"/api/documents/{doc['id']}/text").json()["text"]
    assert text == "Siaran pers\nDinas menjawab temuan audit."


def test_scanned_pdf_without_text_is_empty(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int]
) -> None:
    case = make_case(db_session)
    source_id = _upload(db_client, case.id, make_pdf([[], []])).json()["source"]["id"]

    run_jobs()

    [doc] = db_client.get(f"/api/sources/{source_id}").json()["documents"]
    assert (doc["parse_status"], doc["page_count"]) == ("empty", 2)


def test_unreadable_pdf_fails_parsing_but_stays_captured(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int]
) -> None:
    case = make_case(db_session)
    source_id = _upload(db_client, case.id, b"%PDF-1.7 broken").json()["source"]["id"]

    run_jobs()

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert source["status"] == "captured"  # the original bytes are kept
    [doc] = source["documents"]
    assert doc["parse_status"] == "failed"
    assert "not a readable PDF" in doc["parse_error"]


def test_same_file_again_is_a_duplicate(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    first = _upload(db_client, case.id).json()["source"]["id"]

    again = _upload(db_client, case.id, filename="nama-lain.pdf")

    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["source"]["id"] == first
    assert again.json()["source"]["original_filename"] == "laporan-audit.pdf"
    assert db_session.scalar(select(func.count()).select_from(Source)) == 1
    assert db_session.scalar(select(func.count()).select_from(IngestionJob)) == 1


def test_same_file_in_another_case_is_independent(
    db_client: TestClient, db_session: Session
) -> None:
    a, b = make_case(db_session), make_case(db_session)

    first = _upload(db_client, a.id).json()["source"]
    second = _upload(db_client, b.id).json()["source"]

    assert first["id"] != second["id"]
    # Identical bytes are stored once (ADR-0005).
    assert first["documents"][0]["content_sha256"] == second["documents"][0]["content_sha256"]


def test_url_capture_with_same_bytes_is_not_an_upload_duplicate(
    db_client: TestClient, db_session: Session, blobs: LocalBlobStore
) -> None:
    case = make_case(db_session)
    web = make_source(db_session, case.id, status="captured")
    make_document(db_session, web, body=PDF_BYTES, blobs=blobs, content_type="application/pdf")

    response = _upload(db_client, case.id)

    assert response.status_code == 201
    assert response.json()["source"]["id"] != str(web.id)


def test_filename_is_reduced_to_a_display_name(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = _upload(db_client, case.id, filename="..\\..\\rahasia\\laporan.pdf")

    assert response.json()["source"]["original_filename"] == "laporan.pdf"


@pytest.mark.parametrize(
    ("data", "filename", "content_type"),
    [
        (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "foto.png", "image/png"),
        (b"Bukan PDF sama sekali", "palsu.pdf", "application/pdf"),
        (b"<html><body>x</body></html>", "halaman.html", "text/html"),
    ],
)
def test_unsupported_files_are_rejected(
    db_client: TestClient, db_session: Session, data: bytes, filename: str, content_type: str
) -> None:
    case = make_case(db_session)

    response = _upload(db_client, case.id, data, filename, content_type)

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_content_type"
    assert db_session.scalar(select(func.count()).select_from(Source)) == 0


def test_empty_file_is_rejected(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = _upload(db_client, case.id, b"", "kosong.txt", "text/plain")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "empty_file"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"data": {"other": "x"}},
        {"json": {"file": "x"}},
    ],
)
def test_request_without_a_file_is_rejected(
    db_client: TestClient, db_session: Session, kwargs: dict
) -> None:
    case = make_case(db_session)

    response = db_client.post(f"/api/cases/{case.id}/uploads", **kwargs)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "file_required"


def test_two_files_in_one_request_are_rejected(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = db_client.post(
        f"/api/cases/{case.id}/uploads",
        files=[
            ("file", ("a.txt", b"a", "text/plain")),
            ("file", ("b.txt", b"b", "text/plain")),
        ],
    )

    assert response.status_code == 400


def test_upload_to_archived_case_is_refused(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    db_client.post(f"/api/cases/{case.id}/archive")

    response = _upload(db_client, case.id)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "case_archived"


def test_upload_to_unknown_case_is_404(db_client: TestClient) -> None:
    response = _upload(db_client, uuid.uuid4())

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "case_not_found"


def test_upload_needs_the_client_header(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = db_client.post(
        f"/api/cases/{case.id}/uploads",
        files={"file": ("a.txt", b"a", "text/plain")},
        headers={CLIENT_HEADER: ""},
    )

    assert response.status_code == 403


# --- size limits --------------------------------------------------------------------


@pytest.fixture
def small_client(db_settings: Settings, clean_db: Engine) -> Iterator[TestClient]:
    settings = db_settings.model_copy(
        update={"upload_max_pdf_bytes": 4096, "upload_max_text_bytes": 1024}
    )
    with TestClient(create_app(settings), base_url=BASE_URL, headers={CLIENT_HEADER: "test"}) as c:
        yield c


def test_body_far_over_the_limit_is_refused_before_reading(
    small_client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)

    response = _upload(small_client, case.id, b"%PDF-" + b"0" * 200_000)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "too_large"


def test_text_over_the_text_limit_is_refused(small_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = _upload(small_client, case.id, b"a" * 2000, "besar.txt", "text/plain")

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "too_large"
    assert db_session.scalar(select(func.count()).select_from(Source)) == 0


def test_pdf_under_the_pdf_limit_is_accepted(small_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    response = _upload(small_client, case.id, b"%PDF-" + b"0" * 2000)

    assert response.status_code == 201


def test_missing_content_length_is_refused(db_client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)

    def body() -> Iterator[bytes]:
        yield b"--x\r\nContent-Disposition: form-data; name=file; filename=a.txt\r\n\r\na\r\n--x--"

    response = db_client.post(
        f"/api/cases/{case.id}/uploads",
        content=body(),
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )

    assert response.status_code == 411
    assert response.json()["error"]["code"] == "length_required"


# --- parse job failures ---------------------------------------------------------------


def test_missing_original_fails_the_parse(
    db_client: TestClient,
    db_session: Session,
    run_jobs: Callable[[], int],
    blobs: LocalBlobStore,
) -> None:
    case = make_case(db_session)
    source_id = _upload(db_client, case.id, make_pdf([["unik hilang"]])).json()["source"]["id"]
    doc = db_session.scalars(select(Document).where(Document.source_id == source_id)).one()
    (blobs.root / doc.storage_key).unlink()

    run_jobs()

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert source["latest_job"]["status"] == "failed"
    assert source["latest_job"]["error_code"] == "blob_missing"
    assert source["documents"][0]["parse_status"] == "failed"
    assert source["documents"][0]["parse_error"].startswith("blob_missing")


def test_tampered_original_fails_the_parse(
    db_client: TestClient,
    db_session: Session,
    run_jobs: Callable[[], int],
    blobs: LocalBlobStore,
) -> None:
    case = make_case(db_session)
    source_id = _upload(db_client, case.id, make_pdf([["unik diubah"]])).json()["source"]["id"]
    doc = db_session.scalars(select(Document).where(Document.source_id == source_id)).one()
    (blobs.root / doc.storage_key).write_bytes(b"%PDF-1.7 something else")

    run_jobs()

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert source["latest_job"]["error_code"] == "blob_corrupt"
    assert source["documents"][0]["parse_status"] == "failed"


# --- PDFs reached by URL ----------------------------------------------------------------

URL = "https://data.example.go.id/laporan/audit.pdf"


def test_pdf_by_url_is_parsed_by_the_parse_job(
    db_client: TestClient, db_session: Session, run_jobs: Callable[[], int], routes: Routes
) -> None:
    routes[URL] = httpx2.Response(
        200, headers={"content-type": "application/pdf"}, content=PDF_BYTES
    )
    case = make_case(db_session)
    source_id = db_client.post(f"/api/cases/{case.id}/sources", json={"url": URL}).json()["source"][
        "id"
    ]

    assert run_jobs() == 3  # fetch_source, parse_document, index_document

    source = db_client.get(f"/api/sources/{source_id}").json()
    assert source["source_type"] == "web_page"  # DATA_MODEL.md §5.9 d
    assert source["status"] == "captured"
    assert source["title"] == "Laporan Audit Banjir"
    assert source["latest_job"]["kind"] == "index_document"
    [doc] = source["documents"]
    assert (doc["parse_status"], doc["page_count"], doc["http_status"]) == ("parsed", 2, 200)


def test_fetch_again_is_refused_while_the_pdf_is_parsing(
    db_client: TestClient,
    db_session: Session,
    routes: Routes,
    session_factory: sessionmaker[Session],
    blobs: LocalBlobStore,
) -> None:
    routes[URL] = httpx2.Response(
        200, headers={"content-type": "application/pdf"}, content=PDF_BYTES
    )
    case = make_case(db_session)
    submitted = db_client.post(f"/api/cases/{case.id}/sources", json={"url": URL}).json()
    fetcher = make_fetcher(routes)
    fetcher.robots = RobotsCache(fetcher)
    fetch_only = Worker(
        session_factory, {"fetch_source": FetchSourceHandler(fetcher, blobs)}, threads=0
    )
    assert fetch_only.run_once()  # fetched; the parse job is now queued

    response = db_client.post(f"/api/sources/{submitted['source']['id']}/refetch")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "capture_in_progress"
