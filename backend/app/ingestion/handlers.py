"""Job handler for `fetch_source`: fetch a URL safely, store the bytes, extract text."""

import hashlib
import logging

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.ingestion.extract import Extraction, ExtractionError
from app.ingestion.extract.html import extract_html
from app.ingestion.extract.text import extract_text
from app.ingestion.fetcher import PDF, TEXT, FetchResult, SafeFetcher
from app.ingestion.urls import host_of
from app.jobs.queue import ClaimedJob, JobError
from app.sources.models import Document, ParseStatus, Source, SourceStatus
from app.storage.blobs import BlobStore

logger = logging.getLogger("korpus.ingest")


def extract_capture(result: FetchResult) -> Extraction | None:
    """Text from a capture, or None when its parser arrives later (PDF: Milestone 2C)."""
    if result.content_type == TEXT:
        return extract_text(result.body, result.charset)
    if result.content_type == PDF:
        return None
    return extract_html(result.body, result.charset)


def apply_extraction(document: Document, extraction: Extraction) -> None:
    document.parser = extraction.parser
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


class FetchSourceHandler:
    def __init__(self, fetcher: SafeFetcher, blobs: BlobStore) -> None:
        self._fetcher = fetcher
        self._blobs = blobs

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
        try:
            extraction = extract_capture(result)
        except ExtractionError as exc:
            document.parse_status = ParseStatus.FAILED.value
            document.parse_error = str(exc)
            logger.warning("extraction failed", extra=log | {"error": str(exc)})
        else:
            if extraction is not None:
                apply_extraction(document, extraction)
                fill_metadata(source, extraction)
                logger.info(
                    "extraction completed",
                    extra=log | {"parser": extraction.parser, "chars": len(extraction.text)},
                )
        session.add(document)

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
