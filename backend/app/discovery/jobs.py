"""The `discover_search` job: a slow discovery search in the background (GDELT,
OSINT_DESIGN.md §5, §14).

- GDELT refusing (429) counts as an attempt; the search waits 5, 15, then 30 minutes and
  then fails as `provider_rate_limited`. The search shows when it is tried next.
- Korpus's own limiter holding the request back (GDELT still cooling down) sends nothing,
  so the job is put back without counting the attempt (JobDeferred).
- A refused query (`provider_query_rejected`) or another permanent error fails at once.

Every try is written to `discovery_search.attempt_log` (started, finished, outcome, error
code, when it is tried again or how long Korpus holds it back), so the interface can show
the search's progress instead of a single status line.
"""

import logging
import time
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.cases.models import InvestigationCase
from app.core.errors import ApiError
from app.db.base import utcnow
from app.discovery.contract import ProviderError
from app.discovery.models import DiscoverySearch, SearchStatus
from app.discovery.registry import ProviderRegistry
from app.discovery.service import store_results
from app.jobs.queue import ClaimedJob, JobDeferred, JobError, retry_delay

logger = logging.getLogger("korpus.discovery")

DEFAULT_RETRY_SCHEDULE = (timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=30))
DEFER_FALLBACK = timedelta(minutes=1)


def _begin_attempt(search: DiscoverySearch, attempt: int) -> None:
    log = list(search.attempt_log or [])
    log.append({"attempt": attempt, "started_at": utcnow().isoformat(), "outcome": "running"})
    search.attempt_log = log  # a new list, so the JSONB change is saved


def _end_attempt(search: DiscoverySearch, outcome: str, **fields: Any) -> None:
    """Close the open entry, if any (a job can fail before it asked the provider)."""
    log = list(search.attempt_log or [])
    if not log or log[-1].get("outcome") != "running":
        return
    log[-1] = log[-1] | {"outcome": outcome, "finished_at": utcnow().isoformat()} | fields
    search.attempt_log = log


class DiscoverSearchHandler:
    def __init__(self, providers: ProviderRegistry) -> None:
        self._providers = providers

    @staticmethod
    def _search(session: Session, job: ClaimedJob) -> DiscoverySearch:
        search = session.get(DiscoverySearch, job.discovery_search_id)
        if search is None:
            raise JobError("discovery_search_missing", "The search no longer exists.")
        return search

    def run(self, session: Session, job: ClaimedJob) -> None:
        search = self._search(session, job)
        case = session.get(InvestigationCase, search.case_id)
        if case is None or case.is_archived:
            raise JobError("case_archived", "The case was archived before the search ran.")
        try:
            adapter = self._providers.get(search.provider)
        except ApiError as exc:
            raise JobError("provider_not_available", "This provider is not available.") from exc

        search.status = SearchStatus.RUNNING.value
        search.started_at = search.started_at or utcnow()
        _begin_attempt(search, job.attempts)
        session.commit()  # "running" is visible while GDELT takes its time

        started = time.monotonic()
        try:
            items = adapter.search(search.query, search.params or {})
        except ProviderError as error:
            if not error.sent:
                # Korpus held the request back; GDELT was not asked. Wait without a try.
                search.status = SearchStatus.QUEUED.value
                search.error_code = error.code
                search.error_detail = error.detail or None
                delay = error.retry_after or DEFER_FALLBACK
                _end_attempt(search, "held", code=error.code, until=(utcnow() + delay).isoformat())
                session.commit()
                raise JobDeferred(delay, error.code, error.detail) from error
            if error.transient:
                schedule = getattr(adapter, "retry_schedule", DEFAULT_RETRY_SCHEDULE)
                wait = schedule[min(job.attempts, len(schedule)) - 1]
                raise JobError(
                    error.code,
                    error.detail,
                    transient=True,
                    retry_after=max(wait, error.retry_after or timedelta(0)),
                ) from error
            raise
        store_results(session, search, items)
        _end_attempt(search, "answered", result_count=search.result_count)
        logger.info(
            "discovery search finished",
            extra={
                "provider": search.provider,
                "case_id": str(search.case_id),
                "search_id": str(search.id),
                "status": search.status,
                "result_count": search.result_count,
                "attempt": job.attempts,
                "duration_ms": round((time.monotonic() - started) * 1000),
            },
        )

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None:
        search = session.get(DiscoverySearch, job.discovery_search_id)
        if search is None:
            return
        search.error_code = error.code
        search.error_detail = error.detail or None
        retry_at = (utcnow() + retry_delay(job, error)).isoformat() if will_retry else None
        _end_attempt(search, "failed", code=error.code, retry_at=retry_at)
        if will_retry:
            search.status = SearchStatus.QUEUED.value  # waiting; the job has the next time
        else:
            search.status = SearchStatus.FAILED.value
            search.finished_at = utcnow()
        logger.info(
            "discovery search attempt failed",
            extra={
                "provider": search.provider,
                "search_id": str(search.id),
                "error_code": error.code,
                "attempt": job.attempts,
                "will_retry": will_retry,
            },
        )
