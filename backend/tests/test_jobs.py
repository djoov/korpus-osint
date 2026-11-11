"""Job queue and worker (ADR-0006) against the real test database."""

import threading
import uuid
from collections import Counter
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import queue
from app.jobs.models import IngestionJob, JobKind
from app.jobs.queue import ClaimedJob, JobError
from app.jobs.worker import Worker
from tests.factories import make_case, make_source


class RecordingHandler:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.runs: list[uuid.UUID] = []
        self.failures: list[tuple[str, bool]] = []
        self._lock = threading.Lock()

    def run(self, session: Session, job: ClaimedJob) -> None:
        with self._lock:
            self.runs.append(job.id)
        if self.error:
            raise self.error

    def on_failure(self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool):
        self.failures.append((error.code, will_retry))


def _enqueue(session: Session, n: int = 1, **kw) -> list[IngestionJob]:  # noqa: ANN003
    case = make_case(session)
    source = make_source(session, case.id)
    jobs = [
        queue.enqueue(session, JobKind.FETCH_SOURCE, case_id=case.id, source_id=source.id, **kw)
        for _ in range(n)
    ]
    session.commit()
    return jobs


def _job(session: Session, job_id: uuid.UUID) -> IngestionJob:
    session.expire_all()
    return session.get_one(IngestionJob, job_id)


def _worker(factory: sessionmaker[Session], handler: object, **kw) -> Worker:  # noqa: ANN003
    return Worker(factory, {"fetch_source": handler}, threads=0, **kw)  # type: ignore[dict-item]


# --- queue ----------------------------------------------------------------------


def test_claim_takes_a_due_job_and_marks_it_running(db_session: Session) -> None:
    [job] = _enqueue(db_session)

    claimed = queue.claim(db_session)

    assert claimed is not None
    assert claimed.id == job.id and claimed.attempts == 1
    row = _job(db_session, job.id)
    assert row.status == "running"
    assert row.locked_until is not None and row.started_at is not None
    assert queue.claim(db_session) is None  # nothing else is due


def test_future_jobs_are_not_claimed(db_session: Session) -> None:
    [job] = _enqueue(db_session)
    db_session.execute(
        update(IngestionJob).values(
            next_attempt_at=IngestionJob.next_attempt_at + timedelta(hours=1)
        )
    )
    db_session.commit()

    assert queue.claim(db_session) is None


def test_expired_lease_makes_a_running_job_claimable_again(db_session: Session) -> None:
    [job] = _enqueue(db_session)
    first = queue.claim(db_session, lease=timedelta(seconds=-1))  # already expired

    second = queue.claim(db_session)

    assert first is not None and second is not None
    assert second.id == job.id and second.attempts == 2


def test_stale_worker_cannot_overwrite_the_reclaimed_job(db_session: Session) -> None:
    _enqueue(db_session)
    stale = queue.claim(db_session, lease=timedelta(seconds=-1))
    fresh = queue.claim(db_session)
    assert stale is not None and fresh is not None

    assert queue.mark_succeeded(db_session, stale) is False
    assert queue.mark_failed(db_session, stale, JobError("timeout", transient=True)) is False
    assert queue.mark_succeeded(db_session, fresh) is True
    db_session.commit()
    assert _job(db_session, fresh.id).status == "succeeded"


def test_transient_failure_is_requeued_with_backoff(db_session: Session) -> None:
    [job] = _enqueue(db_session)
    claimed = queue.claim(db_session)
    assert claimed is not None

    queue.mark_failed(db_session, claimed, JobError("timeout", "slow host", transient=True))
    db_session.commit()

    row = _job(db_session, job.id)
    assert (row.status, row.error_code, row.error_detail) == ("queued", "timeout", "slow host")
    assert row.locked_until is None
    delay = row.next_attempt_at - row.started_at  # type: ignore[operator]
    assert timedelta(seconds=25) < delay < timedelta(seconds=40)


def test_retry_after_extends_backoff_but_is_capped(db_session: Session) -> None:
    claimed = ClaimedJob(uuid.uuid4(), "fetch_source", uuid.uuid4(), None, None, 1, 3)

    long = JobError("http_429", transient=True, retry_after=timedelta(minutes=5))
    huge = JobError("http_429", transient=True, retry_after=timedelta(days=2))

    assert queue.retry_delay(claimed, long) == timedelta(minutes=5)
    assert queue.retry_delay(claimed, huge) == timedelta(hours=1)
    assert queue.retry_delay(claimed, JobError("timeout", transient=True)) == timedelta(seconds=30)


def test_permanent_failure_and_exhausted_retries_fail_the_job(db_session: Session) -> None:
    permanent, exhausted = _enqueue(db_session, n=2, max_attempts=1)
    a = queue.claim(db_session)
    b = queue.claim(db_session)
    assert a is not None and b is not None

    queue.mark_failed(db_session, a, JobError("http_404"))
    queue.mark_failed(db_session, b, JobError("timeout", transient=True))  # last attempt
    db_session.commit()

    for job in (permanent, exhausted):
        row = _job(db_session, job.id)
        assert row.status == "failed" and row.finished_at is not None


def test_job_target_must_match_kind(db_session: Session) -> None:
    case = make_case(db_session)
    db_session.add(IngestionJob(kind="parse_document", case_id=case.id))

    with pytest.raises(IntegrityError):
        db_session.commit()


# --- worker -----------------------------------------------------------------------


def test_worker_runs_handler_and_marks_success(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    [job] = _enqueue(db_session)
    handler = RecordingHandler()

    assert _worker(session_factory, handler).run_once() is True

    assert handler.runs == [job.id]
    assert _job(db_session, job.id).status == "succeeded"
    assert _worker(session_factory, handler).run_once() is False


def test_worker_retries_transient_errors_and_tells_the_handler(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    [job] = _enqueue(db_session)
    handler = RecordingHandler(JobError("timeout", transient=True))

    _worker(session_factory, handler).run_once()

    assert handler.failures == [("timeout", True)]
    assert _job(db_session, job.id).status == "queued"


def test_unexpected_exception_fails_without_retry(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    [job] = _enqueue(db_session)
    handler = RecordingHandler(RuntimeError("bug with secret-ish detail"))

    _worker(session_factory, handler).run_once()

    row = _job(db_session, job.id)
    assert (row.status, row.error_code, row.error_detail) == (
        "failed",
        "internal_error",
        "RuntimeError",  # the exception message is not stored
    )
    assert handler.failures == [("internal_error", False)]


def test_job_without_handler_fails(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    [job] = _enqueue(db_session)

    Worker(session_factory, {}, threads=0).run_once()

    row = _job(db_session, job.id)
    assert (row.status, row.error_code) == ("failed", "no_handler")


def test_job_whose_lease_keeps_expiring_is_abandoned(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    [job] = _enqueue(db_session, max_attempts=1)
    queue.claim(db_session, lease=timedelta(seconds=-1))  # attempt 1, then "crashed"
    handler = RecordingHandler()

    _worker(session_factory, handler).run_once()  # reclaimed as attempt 2 > max 1

    assert handler.runs == []
    assert _job(db_session, job.id).error_code == "abandoned"


def test_handler_work_is_rolled_back_when_it_fails(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    [job] = _enqueue(db_session)

    class WritesThenFails(RecordingHandler):
        def run(self, session: Session, job: ClaimedJob) -> None:
            session.execute(update(IngestionJob).where(IngestionJob.id == job.id).values(kind="x"))
            raise JobError("http_404")

    _worker(session_factory, WritesThenFails()).run_once()

    assert _job(db_session, job.id).kind == "fetch_source"


def test_threads_process_each_job_exactly_once(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    jobs = _enqueue(db_session, n=20)
    handler = RecordingHandler()
    worker = Worker(session_factory, {"fetch_source": handler}, threads=4, poll_interval_s=0.05)

    worker.start()
    try:
        for _ in range(200):
            done = db_session.scalar(
                select(IngestionJob.id).where(IngestionJob.status != "succeeded").limit(1)
            )
            db_session.rollback()
            if done is None:
                break
            threading.Event().wait(0.05)
    finally:
        worker.stop()

    assert not worker.running
    assert Counter(handler.runs) == Counter(j.id for j in jobs)
    assert all(c == 1 for c in Counter(handler.runs).values())


def test_worker_with_zero_threads_does_not_start(session_factory: sessionmaker[Session]) -> None:
    worker = Worker(session_factory, {}, threads=0)
    worker.start()

    assert not worker.running
