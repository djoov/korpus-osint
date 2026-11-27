"""Write operations on sources: submit a URL, retry a failure, refetch a capture."""

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cases.service import CaseArchived, get_case
from app.core.errors import ApiError
from app.db.base import utcnow
from app.ingestion.urls import UrlNotAllowed, canonicalize, host_of, validate_url
from app.jobs import queue
from app.jobs.models import IngestionJob, JobKind, JobStatus
from app.sources.models import RetrievalMethod, Source, SourceStatus, SourceType
from app.sources.service import SourceNotFound

logger = logging.getLogger("korpus.ingest")

# Sources that can be fetched or collected again (retry, refetch).
FETCHABLE_TYPES = frozenset(
    {
        SourceType.WEB_PAGE.value,
        SourceType.RSS_ITEM.value,
        SourceType.NEWS_ARTICLE.value,
        SourceType.WIKIDATA_ENTITY.value,
        SourceType.RDAP_RECORD.value,
    }
)


class CaptureInProgress(ApiError):
    status_code = 409
    code = "capture_in_progress"
    message = "This source is already queued or being fetched."


class SourceNotFailed(ApiError):
    status_code = 409
    code = "source_not_failed"
    message = "Only failed sources can be retried."


class SourceNotCaptured(ApiError):
    status_code = 409
    code = "source_not_captured"
    message = "Only captured sources can be fetched again. Use retry for failed sources."


class NotFetchable(ApiError):
    status_code = 409
    code = "not_fetchable"
    message = "This source has no URL to fetch."


def _existing(session: Session, case_id: uuid.UUID, canonical_url: str) -> Source | None:
    return session.scalars(
        select(Source).where(Source.case_id == case_id, Source.canonical_url == canonical_url)
    ).first()


def submit_url(session: Session, case_id: uuid.UUID, raw_url: str) -> tuple[Source, bool]:
    """Returns (source, duplicate). New sources get a queued fetch job."""
    case = get_case(session, case_id)
    if case.is_archived:
        raise CaseArchived()
    try:
        validate_url(raw_url)
    except UrlNotAllowed as exc:
        logger.info("url rejected", extra={"case_id": str(case_id), "reason": exc.reason})
        raise
    canonical = canonicalize(raw_url)
    existing = _existing(session, case_id, canonical)
    if existing is not None:
        logger.info("dedup hit", extra={"source_id": str(existing.id)})
        return existing, True

    source = Source(
        case_id=case_id,
        source_type=SourceType.WEB_PAGE.value,
        retrieval_method=RetrievalMethod.MANUAL_URL.value,
        submitted_url=raw_url.strip(),
        canonical_url=canonical,
        status=SourceStatus.PENDING.value,
    )
    session.add(source)
    try:
        session.flush()
    except IntegrityError:  # another request inserted the same URL just now
        session.rollback()
        existing = _existing(session, case_id, canonical)
        if existing is None:
            raise
        return existing, True
    queue.enqueue(session, JobKind.FETCH_SOURCE, case_id=case_id, source_id=source.id)
    session.commit()
    logger.info(
        "source submitted",
        extra={"source_id": str(source.id), "case_id": str(case_id), "host": host_of(canonical)},
    )
    return source, False


def _load_for_capture(session: Session, source_id: uuid.UUID) -> Source:
    source = session.get(Source, source_id, with_for_update=True)
    if source is None:
        raise SourceNotFound()
    if get_case(session, source.case_id).is_archived:
        raise CaseArchived()
    if source.source_type not in FETCHABLE_TYPES or not source.submitted_url:
        raise NotFetchable()
    active = session.scalar(
        select(IngestionJob.id).where(
            IngestionJob.source_id == source_id,
            # Indexing a capture does not block taking a new one.
            IngestionJob.kind.in_([JobKind.FETCH_SOURCE.value, JobKind.PARSE_DOCUMENT.value]),
            IngestionJob.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
        )
    )
    if active is not None:
        raise CaptureInProgress()
    return source


def _requeue(session: Session, source: Source) -> Source:
    queue.enqueue(session, JobKind.FETCH_SOURCE, case_id=source.case_id, source_id=source.id)
    source.updated_at = utcnow()
    session.commit()
    return source


def retry_source(session: Session, source_id: uuid.UUID) -> Source:
    source = _load_for_capture(session, source_id)
    if source.status != SourceStatus.FAILED.value:
        raise SourceNotFailed()
    source.status = SourceStatus.PENDING.value
    source.error_code = None
    source.error_detail = None
    logger.info("source retry queued", extra={"source_id": str(source.id)})
    return _requeue(session, source)


def refetch_source(session: Session, source_id: uuid.UUID) -> Source:
    source = _load_for_capture(session, source_id)
    if source.status != SourceStatus.CAPTURED.value:
        raise SourceNotCaptured()
    logger.info("source refetch queued", extra={"source_id": str(source.id)})
    return _requeue(session, source)
