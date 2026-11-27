"""In-process worker threads that run queued jobs (ADR-0006)."""

import logging
import threading
import time
from collections.abc import Mapping
from typing import Protocol

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import queue
from app.jobs.queue import ClaimedJob, JobError

logger = logging.getLogger("korpus.jobs")


class JobHandler(Protocol):
    """One handler per job kind.

    `run` does the work inside `session`; the worker commits it together with the job's
    success. `on_failure` records the failure on the target (for example
    `source.status = failed`). It is called for every failed attempt; `will_retry` tells
    whether the queue will try again, so the target can show "retrying" instead.
    """

    def run(self, session: Session, job: ClaimedJob) -> None: ...

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None: ...


class Worker:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        handlers: Mapping[str, JobHandler],
        threads: int = 2,
        poll_interval_s: float = 1.0,
    ) -> None:
        self._sessions = session_factory
        self._handlers = handlers
        self._thread_count = threads
        self._poll_interval_s = poll_interval_s
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # --- lifecycle ------------------------------------------------------------------

    def start(self) -> None:
        if self._thread_count == 0 or self._threads:
            return
        self._stop.clear()
        for i in range(self._thread_count):
            thread = threading.Thread(target=self._loop, name=f"korpus-worker-{i}", daemon=True)
            thread.start()
            self._threads.append(thread)
        logger.info("worker started", extra={"threads": self._thread_count})

    def stop(self, timeout_s: float = 10.0) -> None:
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout_s)
        self._threads.clear()
        logger.info("worker stopped")

    @property
    def running(self) -> bool:
        return any(t.is_alive() for t in self._threads)

    def _loop(self) -> None:
        failures = 0
        while not self._stop.is_set():
            try:
                worked = self.run_once()
                failures = 0
            except OperationalError:
                # Database unreachable: back off up to 30 s, keep the thread alive.
                failures += 1
                logger.warning("worker cannot reach database", extra={"consecutive": failures})
                self._stop.wait(min(30.0, self._poll_interval_s * 2**failures))
                continue
            except Exception:
                logger.exception("worker loop error")
                self._stop.wait(self._poll_interval_s)
                continue
            if not worked:
                self._stop.wait(self._poll_interval_s)

    # --- one job --------------------------------------------------------------------

    def run_once(self) -> bool:
        """Claim and process one due job. Returns False if there was nothing to do."""
        with self._sessions() as session:
            job = queue.claim(session)
        if job is None:
            return False

        log = {"job_id": str(job.id), "kind": job.kind, "attempt": job.attempts}
        started = time.monotonic()
        handler = self._handlers.get(job.kind)
        try:
            if handler is None:
                raise JobError("no_handler", f"No handler registered for job kind {job.kind!r}.")
            if job.attempts > job.max_attempts:
                raise JobError("abandoned", "The job's lease expired too many times.")
            logger.info("job started", extra=log)
            with self._sessions() as session:
                handler.run(session, job)
                if queue.mark_succeeded(session, job):
                    session.commit()
                else:
                    session.rollback()
                    logger.warning("job lease lost; result discarded", extra=log)
                    return True
            logger.info(
                "job succeeded",
                extra=log | {"duration_ms": round((time.monotonic() - started) * 1000)},
            )
        except queue.JobDeferred as deferred:
            with self._sessions() as session:
                if queue.mark_deferred(session, job, deferred.delay):
                    session.commit()
                else:
                    session.rollback()
            logger.info(
                "job deferred",
                extra=log
                | {"reason": deferred.code, "delay_s": round(deferred.delay.total_seconds())},
            )
        except JobError as error:
            self._fail(handler, job, error, log)
        except Exception as exc:
            # A bug, not a source problem: do not retry, keep the traceback in the log only.
            logger.exception("job crashed", extra=log)
            self._fail(handler, job, JobError("internal_error", type(exc).__name__), log)
        return True

    def _fail(
        self, handler: JobHandler | None, job: ClaimedJob, error: JobError, log: dict
    ) -> None:
        retry = queue.will_retry(job, error)
        with self._sessions() as session:
            if not queue.mark_failed(session, job, error):
                session.rollback()
                logger.warning("job lease lost; failure discarded", extra=log)
                return
            if handler is not None:
                handler.on_failure(session, job, error, retry)
            session.commit()
        logger.warning(
            "job failed",
            extra=log | {"error_code": error.code, "will_retry": retry},
        )
