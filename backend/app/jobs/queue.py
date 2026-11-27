"""Job queue operations on `ingestion_job` (ADR-0006).

Claiming uses `FOR UPDATE SKIP LOCKED`, so concurrent workers never take the same job.
`attempts` doubles as a fencing token: completing or failing a job only succeeds if the
attempt number still matches, so a worker whose lease expired cannot overwrite the
result of the worker that reclaimed the job.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import ColumnElement, exists, func, or_, select, update
from sqlalchemy.orm import Session, aliased

from app.jobs.models import DEFAULT_MAX_ATTEMPTS, IngestionJob, JobKind, JobStatus

LEASE = timedelta(minutes=5)
BACKOFF = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10))
MAX_RETRY_AFTER = timedelta(hours=1)
# Kinds that run one at a time across all workers. Indexing keeps the local model busy
# for minutes; a second indexing job would only wait for it and hold a worker thread
# that fetches and parsing could use (RAG_DESIGN.md §5).
# GDELT allows about one search every few minutes (OSINT_DESIGN.md §1.4): one at a time.
SERIAL_KINDS = (JobKind.INDEX_DOCUMENT.value, JobKind.DISCOVER_SEARCH.value)
# Claims take turns on this transaction-level advisory lock, so the serial-kind check
# sees every committed claim. A claim lasts milliseconds; the lock ends with its commit.
CLAIM_LOCK_KEY = 0x4B6F7270  # "Korp"


class JobError(Exception):
    """Raised by handlers. `transient` errors are retried until max_attempts."""

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        transient: bool = False,
        retry_after: timedelta | None = None,
    ) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.transient = transient
        self.retry_after = retry_after


class JobDeferred(Exception):
    """Raised by a handler that could not start its work yet and sent nothing (for example
    a provider still cooling down). The job goes back to the queue after `delay` without
    counting the attempt, so waiting never exhausts the retries."""

    def __init__(self, delay: timedelta, code: str = "deferred", detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.delay = delay
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class ClaimedJob:
    id: uuid.UUID
    kind: str
    case_id: uuid.UUID
    source_id: uuid.UUID | None
    document_id: uuid.UUID | None
    attempts: int
    max_attempts: int
    feed_id: uuid.UUID | None = None
    inquiry_id: uuid.UUID | None = None
    discovery_search_id: uuid.UUID | None = None


def enqueue(
    session: Session,
    kind: JobKind,
    *,
    case_id: uuid.UUID,
    source_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    feed_id: uuid.UUID | None = None,
    inquiry_id: uuid.UUID | None = None,
    discovery_search_id: uuid.UUID | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
) -> IngestionJob:
    """Add a job to the session. The caller commits, together with the records it targets.
    The database checks that the targets match the kind."""
    job = IngestionJob(
        kind=kind.value,
        case_id=case_id,
        source_id=source_id,
        document_id=document_id,
        feed_id=feed_id,
        inquiry_id=inquiry_id,
        discovery_search_id=discovery_search_id,
        max_attempts=max_attempts,
    )
    session.add(job)
    return job


def claim(session: Session, lease: timedelta = LEASE) -> ClaimedJob | None:
    """Atomically take the next due job (or one whose lease expired) and commit.

    A job of a serial kind is not taken while another job of that kind holds a live
    lease. Claims are serialized by an advisory lock, so two workers starting at the
    same instant cannot both take one.
    """
    session.execute(select(func.pg_advisory_xact_lock(CLAIM_LOCK_KEY)))
    now = func.now()
    other = aliased(IngestionJob)
    serial_busy = exists().where(
        other.kind == IngestionJob.kind,
        other.id != IngestionJob.id,
        other.status == JobStatus.RUNNING.value,
        other.locked_until >= now,
    )
    due = (
        select(IngestionJob.id)
        .where(
            or_(
                (IngestionJob.status == JobStatus.QUEUED.value)
                & (IngestionJob.next_attempt_at <= now),
                (IngestionJob.status == JobStatus.RUNNING.value)
                & (IngestionJob.locked_until < now),
            ),
            ~(IngestionJob.kind.in_(SERIAL_KINDS) & serial_busy),
        )
        .order_by(IngestionJob.next_attempt_at)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    row = session.execute(
        update(IngestionJob)
        .where(IngestionJob.id == due)
        .values(
            status=JobStatus.RUNNING.value,
            attempts=IngestionJob.attempts + 1,
            locked_until=func.now() + lease,
            started_at=func.now(),
        )
        .returning(
            IngestionJob.id,
            IngestionJob.kind,
            IngestionJob.case_id,
            IngestionJob.source_id,
            IngestionJob.document_id,
            IngestionJob.attempts,
            IngestionJob.max_attempts,
            IngestionJob.feed_id,
            IngestionJob.inquiry_id,
            IngestionJob.discovery_search_id,
        )
    ).first()
    session.commit()
    return ClaimedJob(*row) if row else None


def _owned(job: ClaimedJob) -> ColumnElement[bool]:
    return (
        (IngestionJob.id == job.id)
        & (IngestionJob.attempts == job.attempts)
        & (IngestionJob.status == JobStatus.RUNNING.value)
    )


def extend_lease(session: Session, job: ClaimedJob, lease: timedelta = LEASE) -> bool:
    result = session.execute(
        update(IngestionJob).where(_owned(job)).values(locked_until=func.now() + lease)
    )
    session.commit()
    return result.rowcount == 1  # type: ignore[attr-defined]


def mark_succeeded(session: Session, job: ClaimedJob) -> bool:
    """Returns False if the job is no longer ours (lease lost); the caller must not commit."""
    result = session.execute(
        update(IngestionJob)
        .where(_owned(job))
        .values(
            status=JobStatus.SUCCEEDED.value,
            locked_until=None,
            finished_at=func.now(),
            error_code=None,
            error_detail=None,
        )
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


def will_retry(job: ClaimedJob, error: JobError) -> bool:
    return error.transient and job.attempts < job.max_attempts


def retry_delay(job: ClaimedJob, error: JobError) -> timedelta:
    delay = BACKOFF[min(job.attempts, len(BACKOFF)) - 1]
    if error.retry_after is not None:
        delay = max(delay, min(error.retry_after, MAX_RETRY_AFTER))
    return delay


def mark_deferred(session: Session, job: ClaimedJob, delay: timedelta) -> bool:
    """Back to the queue after `delay`; the attempt is given back. False if the lease was
    lost (the caller must not commit)."""
    result = session.execute(
        update(IngestionJob)
        .where(_owned(job))
        .values(
            status=JobStatus.QUEUED.value,
            attempts=IngestionJob.attempts - 1,
            locked_until=None,
            next_attempt_at=func.now() + min(delay, MAX_RETRY_AFTER),
        )
    )
    return result.rowcount == 1  # type: ignore[attr-defined]


def mark_failed(session: Session, job: ClaimedJob, error: JobError) -> bool:
    """Re-queue a transient failure with backoff, or fail permanently. Returns ownership."""
    values: dict[str, object] = {
        "locked_until": None,
        "error_code": error.code,
        "error_detail": error.detail[:2000] or None,
    }
    if will_retry(job, error):
        values |= {
            "status": JobStatus.QUEUED.value,
            "next_attempt_at": func.now() + retry_delay(job, error),
        }
    else:
        values |= {"status": JobStatus.FAILED.value, "finished_at": func.now()}
    result = session.execute(update(IngestionJob).where(_owned(job)).values(**values))
    return result.rowcount == 1  # type: ignore[attr-defined]
