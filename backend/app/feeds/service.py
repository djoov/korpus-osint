"""Feed registration, listing, and on-demand polling (Milestone 2D).

Feeds are polled only when the user asks: once when registered, then with "Poll now".
There is no schedule (IMPLEMENTATION_PLAN.md, Phase 2 scope decisions).
"""

import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cases.service import CaseArchived, get_case
from app.core.errors import ApiError
from app.db.base import utcnow
from app.feeds.models import Feed, FeedStatus
from app.feeds.schemas import FeedRead
from app.ingestion.urls import UrlNotAllowed, canonicalize, host_of, validate_url
from app.jobs import queue
from app.jobs.models import IngestionJob, JobKind, JobStatus
from app.sources.models import Source
from app.sources.schemas import JobRead

logger = logging.getLogger("korpus.feeds")

ACTIVE_JOB = (JobStatus.QUEUED.value, JobStatus.RUNNING.value)


class FeedNotFound(ApiError):
    status_code = 404
    code = "feed_not_found"
    message = "Feed not found."


class PollInProgress(ApiError):
    status_code = 409
    code = "poll_in_progress"
    message = "This feed is already queued or being polled."


def _existing(session: Session, case_id: uuid.UUID, canonical_url: str) -> Feed | None:
    return session.scalars(
        select(Feed).where(Feed.case_id == case_id, Feed.canonical_url == canonical_url)
    ).first()


def register_feed(session: Session, case_id: uuid.UUID, raw_url: str) -> tuple[Feed, bool]:
    """Returns (feed, duplicate). A new feed gets its first poll queued."""
    case = get_case(session, case_id)
    if case.is_archived:
        raise CaseArchived()
    try:
        validate_url(raw_url)
    except UrlNotAllowed as exc:
        logger.info("feed url rejected", extra={"case_id": str(case_id), "reason": exc.reason})
        raise
    canonical = canonicalize(raw_url)
    existing = _existing(session, case_id, canonical)
    if existing is not None:
        return existing, True

    feed = Feed(
        case_id=case_id,
        submitted_url=raw_url.strip(),
        canonical_url=canonical,
        status=FeedStatus.ACTIVE.value,
    )
    session.add(feed)
    try:
        session.flush()
    except IntegrityError:  # registered by a concurrent request just now
        session.rollback()
        existing = _existing(session, case_id, canonical)
        if existing is None:
            raise
        return existing, True
    queue.enqueue(session, JobKind.POLL_FEED, case_id=case_id, feed_id=feed.id)
    session.commit()
    logger.info(
        "feed registered",
        extra={"feed_id": str(feed.id), "case_id": str(case_id), "host": host_of(canonical)},
    )
    return feed, False


def poll_feed(session: Session, feed_id: uuid.UUID) -> Feed:
    """Queue a poll now. One poll per feed at a time."""
    feed = session.get(Feed, feed_id, with_for_update=True)
    if feed is None:
        raise FeedNotFound()
    if get_case(session, feed.case_id).is_archived:
        raise CaseArchived()
    active = session.scalar(
        select(IngestionJob.id).where(
            IngestionJob.feed_id == feed_id, IngestionJob.status.in_(ACTIVE_JOB)
        )
    )
    if active is not None:
        raise PollInProgress()
    queue.enqueue(session, JobKind.POLL_FEED, case_id=feed.case_id, feed_id=feed.id)
    feed.updated_at = utcnow()
    session.commit()
    logger.info("feed poll queued", extra={"feed_id": str(feed.id)})
    return feed


def _reads(session: Session, feeds: list[Feed]) -> list[FeedRead]:
    ids = [f.id for f in feeds]
    if not ids:
        return []
    jobs = {
        job.feed_id: job
        for job in session.scalars(
            select(IngestionJob)
            .where(IngestionJob.feed_id.in_(ids))
            .ext(distinct_on(IngestionJob.feed_id))
            .order_by(IngestionJob.feed_id, IngestionJob.created_at.desc())
        )
    }
    rows = session.execute(
        select(Source.feed_id, func.count()).where(Source.feed_id.in_(ids)).group_by(Source.feed_id)
    )
    counts = {feed_id: n for feed_id, n in rows}
    return [
        FeedRead.model_validate(
            {
                **{name: getattr(f, name) for name in FeedRead.model_fields if hasattr(f, name)},
                "source_count": counts.get(f.id, 0),
                "latest_job": JobRead.model_validate(jobs[f.id]) if f.id in jobs else None,
            }
        )
        for f in feeds
    ]


def list_feeds(
    session: Session, case_id: uuid.UUID, limit: int, offset: int
) -> tuple[list[FeedRead], int]:
    get_case(session, case_id)  # 404 for unknown cases
    query = select(Feed).where(Feed.case_id == case_id)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    feeds = session.scalars(
        query.order_by(Feed.created_at.desc(), Feed.id).limit(limit).offset(offset)
    ).all()
    return _reads(session, list(feeds)), total


def get_feed(session: Session, feed_id: uuid.UUID) -> FeedRead:
    feed = session.get(Feed, feed_id)
    if feed is None:
        raise FeedNotFound()
    return _reads(session, [feed])[0]
