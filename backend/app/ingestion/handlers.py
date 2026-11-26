"""Ingestion job handlers.

- `fetch_source`: fetch a URL safely, store the bytes, extract HTML and plain text inline.
  A PDF is stored and handed to `parse_document`, which parses it in its own job.
  Sources from a provider API (Wikidata) are handed to the collector registered for
  their `retrieval_method` instead (`collect.py`).
- `parse_document`: parse bytes already in storage (uploads and fetched PDFs).

A parser that cannot read the bytes marks the document `failed`; the job still succeeds,
because the capture itself is valid. `document.parse_status` is the one place to look.
"""

import hashlib
import logging
from collections.abc import Callable, Mapping

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.ingestion.collect import Collector
from app.ingestion.extract import Extraction, ExtractionError
from app.ingestion.extract.html import extract_html
from app.ingestion.extract.pdf import DEFAULT_MAX_PAGES, extract_pdf
from app.ingestion.extract.text import extract_text
from app.ingestion.fetcher import HTML_TYPES, PDF, TEXT, SafeFetcher
from app.ingestion.urls import host_of
from app.jobs import queue
from app.jobs.models import JobKind
from app.jobs.queue import ClaimedJob, JobError
from app.rag.indexing import enqueue_indexing
from app.sources.models import Document, ParseStatus, Source, SourceStatus
from app.storage.blobs import BlobStore

logger = logging.getLogger("korpus.ingest")


def extract_bytes(
    content_type: str,
    data: bytes,
    charset: str | None = None,
    *,
    max_pdf_pages: int = DEFAULT_MAX_PAGES,
) -> Extraction:
    """Text and metadata from stored bytes of a detected content type."""
    if content_type == PDF:
        return extract_pdf(data, max_pdf_pages)
    if content_type == TEXT:
        return extract_text(data, charset)
    if content_type in HTML_TYPES:
        return extract_html(data, charset)
    raise ExtractionError(f"No parser for content type {content_type!r}.")


def apply_extraction(document: Document, extraction: Extraction) -> None:
    document.parser = extraction.parser
    document.parse_error = None
    document.extracted_text = extraction.text
    document.text_sha256 = hashlib.sha256(extraction.text.encode("utf-8")).hexdigest()
    document.language = extraction.language
    document.page_count = extraction.page_count
    document.parse_status = (ParseStatus.PARSED if extraction.text else ParseStatus.EMPTY).value


def fill_metadata(source: Source, extraction: Extraction) -> None:
    """Fill only fields that are still empty: earlier or feed-provided values win."""
    if not source.title and extraction.title:
        source.title = extraction.title
    if not source.author and extraction.author:
        source.author = extraction.author
    if not source.source_name and extraction.site_name:
        source.source_name = extraction.site_name
    if source.published_at is None and extraction.published_at is not None:
        source.published_at = extraction.published_at
        source.published_at_raw = source.published_at_raw or extraction.published_at_raw


def _record_extraction(
    session: Session,
    document: Document,
    source: Source,
    extract: Callable[[], Extraction],
    log: dict,
) -> None:
    try:
        extraction = extract()
    except ExtractionError as exc:
        document.parse_status = ParseStatus.FAILED.value
        document.parse_error = str(exc)
        logger.warning("extraction failed", extra=log | {"error": str(exc)})
        return
    apply_extraction(document, extraction)
    fill_metadata(source, extraction)
    if document.parse_status == ParseStatus.PARSED.value:
        session.flush()  # assigns document.id for the job
        enqueue_indexing(session, document)  # committed with the extraction
    logger.info(
        "extraction completed",
        extra=log
        | {
            "parser": extraction.parser,
            "chars": len(extraction.text),
            "parse_status": document.parse_status,
        },
    )


class FetchSourceHandler:
    def __init__(
        self,
        fetcher: SafeFetcher,
        blobs: BlobStore,
        collectors: Mapping[str, Collector] | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._blobs = blobs
        self._collectors = dict(collectors or {})

    def run(self, session: Session, job: ClaimedJob) -> None:
        source = session.get(Source, job.source_id)
        if source is None:
            raise JobError("source_missing", "The source no longer exists.")
        if not source.submitted_url:
            raise JobError("no_url", "The source has no URL to fetch.")
        log = {"source_id": str(source.id), "host": host_of(source.submitted_url)}

        now = utcnow()
        source.status = SourceStatus.FETCHING.value
        source.last_attempt_at = now
        source.updated_at = now
        session.commit()  # make "fetching" visible while the request runs

        collector = self._collectors.get(source.retrieval_method)
        if collector is not None:
            self._collect(session, source, collector, log)
            return

        result = self._fetcher.fetch(source.submitted_url, purpose="page")
        stored = self._blobs.put_bytes(result.body, max_bytes=len(result.body))
        captured_at = utcnow()
        document = Document(
            source_id=source.id,
            case_id=source.case_id,
            captured_at=captured_at,
            http_status=result.status,
            content_type=result.content_type,
            byte_size=stored.size,
            content_sha256=stored.sha256,
            storage_key=stored.key,
        )
        session.add(document)
        if result.content_type == PDF:
            session.flush()  # assigns document.id for the job
            queue.enqueue(
                session,
                JobKind.PARSE_DOCUMENT,
                case_id=source.case_id,
                source_id=source.id,
                document_id=document.id,
            )
        else:
            _record_extraction(
                session,
                document,
                source,
                lambda: extract_bytes(result.content_type, result.body, result.charset),
                log,
            )

        source.final_url = result.final_url
        source.status = SourceStatus.CAPTURED.value
        source.error_code = None
        source.error_detail = None
        source.first_collected_at = source.first_collected_at or captured_at
        source.updated_at = captured_at
        logger.info(
            "source captured",
            extra=log | {"sha256": stored.sha256, "parse_status": document.parse_status},
        )

    def _collect(self, session: Session, source: Source, collector: Collector, log: dict) -> None:
        collected = collector.collect(session, source)
        stored = self._blobs.put_bytes(collected.body, max_bytes=len(collected.body))
        captured_at = utcnow()
        document = Document(
            source_id=source.id,
            case_id=source.case_id,
            captured_at=captured_at,
            http_status=200,
            content_type=collected.content_type,
            byte_size=stored.size,
            content_sha256=stored.sha256,
            storage_key=stored.key,
        )
        session.add(document)
        _record_extraction(session, document, source, lambda: collected.extraction, log)
        source.final_url = collected.final_url
        source.status = SourceStatus.CAPTURED.value
        source.error_code = None
        source.error_detail = None
        source.first_collected_at = source.first_collected_at or captured_at
        source.updated_at = captured_at
        logger.info(
            "source collected",
            extra=log | {"sha256": stored.sha256, "parse_status": document.parse_status},
        )

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None:
        source = session.get(Source, job.source_id)
        if source is None:
            return
        now = utcnow()
        if source.first_collected_at is not None:
            # A refetch failed: the earlier captures stay valid.
            source.status = SourceStatus.CAPTURED.value
        else:
            source.status = (SourceStatus.PENDING if will_retry else SourceStatus.FAILED).value
        source.error_code = error.code
        source.error_detail = error.detail or None
        source.last_attempt_at = now
        source.updated_at = now


class ParseDocumentHandler:
    def __init__(self, blobs: BlobStore, max_pdf_pages: int = DEFAULT_MAX_PAGES) -> None:
        self._blobs = blobs
        self._max_pdf_pages = max_pdf_pages

    def _read(self, document: Document) -> bytes:
        try:
            with self._blobs.open(document.storage_key) as stored:
                data = stored.read()
        except (FileNotFoundError, ValueError) as exc:
            raise JobError("blob_missing", "The original file is missing from storage.") from exc
        if hashlib.sha256(data).hexdigest() != document.content_sha256:
            raise JobError("blob_corrupt", "The stored file does not match its recorded hash.")
        return data

    def run(self, session: Session, job: ClaimedJob) -> None:
        document = session.get(Document, job.document_id)
        if document is None:
            raise JobError("document_missing", "The document no longer exists.")
        source = session.get(Source, document.source_id)
        if source is None:
            raise JobError("source_missing", "The source no longer exists.")
        log = {
            "source_id": str(source.id),
            "document_id": str(document.id),
            "content_type": document.content_type,
        }
        data = self._read(document)
        _record_extraction(
            session,
            document,
            source,
            lambda: extract_bytes(document.content_type, data, max_pdf_pages=self._max_pdf_pages),
            log,
        )
        now = utcnow()
        document.updated_at = now
        source.updated_at = now

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None:
        if will_retry:
            return
        document = session.get(Document, job.document_id)
        if document is None:
            return
        document.parse_status = ParseStatus.FAILED.value
        document.parse_error = f"{error.code}: {error.detail}" if error.detail else error.code
        document.updated_at = utcnow()
