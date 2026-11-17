"""A stand-in for the index handler in ingestion tests: extraction now queues indexing,
which these tests do not exercise (test_indexing.py does)."""

from sqlalchemy.orm import Session

from app.jobs.queue import ClaimedJob, JobError


class SkipIndexing:
    def run(self, session: Session, job: ClaimedJob) -> None:
        pass

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None:
        pass
