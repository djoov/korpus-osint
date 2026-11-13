"""`poll_feed` job: fetch a feed and turn its newest entries into sources.

Each new entry becomes an `rss_item` source with the feed's metadata (title, author,
publication date) and a queued `fetch_source` job, so the article itself is captured
exactly like a manually added URL. An entry whose URL is already in the case (from this
feed, another feed, or added by hand) is left alone.

Conditional GET (`ETag` / `Last-Modified`) saves re-downloading a feed that did not
change. The feed document itself is not stored: provenance lives on each source
(`feed_id`, `adapter`, the entry's own dates) and on the captured article.
"""

import logging
import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.cases.models import InvestigationCase
from app.db.base import utcnow
from app.feeds.models import Feed, FeedStatus
from app.feeds.parse import ADAPTER, FeedParseError, ParsedFeed, newest, parse_feed
from app.ingestion.fetcher import SafeFetcher
from app.ingestion.urls import UrlNotAllowed, canonicalize, host_of, validate_url
from app.jobs import queue
from app.jobs.models import JobKind
from app.jobs.queue import ClaimedJob, JobError
from app.sources.models import RetrievalMethod, Source, SourceStatus, SourceType

logger = logging.getLogger("korpus.feeds")

MAX_ENTRIES_PER_POLL = 50
SOURCE_NAME_MAX = 300


class PollFeedHandler:
    def __init__(self, fetcher: SafeFetcher, max_entries: int = MAX_ENTRIES_PER_POLL) -> None:
        self._fetcher = fetcher
        self._max_entries = max_entries

    def run(self, session: Session, job: ClaimedJob) -> None:
        feed = session.get(Feed, job.feed_id)
        if feed is None:
            raise JobError("feed_missing", "The feed no longer exists.")
        case = session.get(InvestigationCase, feed.case_id)
        if case is None or case.is_archived:
            raise JobError("case_archived", "The case is archived; nothing was collected.")
        log = {"feed_id": str(feed.id), "host": host_of(feed.submitted_url)}

        now = utcnow()
        feed.last_polled_at = now
        feed.updated_at = now
        session.commit()  # the poll time is visible while the request runs

        conditional = {
            "If-None-Match": feed.etag or "",
            "If-Modified-Since": feed.last_modified or "",
        }
        result = self._fetcher.fetch(feed.submitted_url, purpose="feed", conditional=conditional)
        if result.not_modified:
            self._succeeded(feed, new=0, seen=feed.last_seen_items)
            logger.info("feed not modified", extra=log)
            return

        try:
            parsed = parse_feed(result.body, result.final_url)
        except FeedParseError as exc:
            raise JobError("feed_unreadable", str(exc)) from exc

        new = self._collect(session, feed, parsed)
        feed.final_url = result.final_url
        feed.title = parsed.title or feed.title
        feed.site_url = parsed.site_url or feed.site_url
        feed.etag = result.etag
        feed.last_modified = result.last_modified
        self._succeeded(feed, new=new, seen=len(parsed.entries))
        logger.info(
            "feed polled",
            extra=log | {"format": parsed.format, "entries": len(parsed.entries), "new": new},
        )

    @staticmethod
    def _succeeded(feed: Feed, *, new: int, seen: int | None) -> None:
        now = utcnow()
        feed.status = FeedStatus.ACTIVE.value
        feed.error_code = None
        feed.error_detail = None
        feed.last_success_at = now
        feed.last_new_items = new
        feed.last_seen_items = seen
        feed.updated_at = now

    def _collect(self, session: Session, feed: Feed, parsed: ParsedFeed) -> int:
        """Insert sources for the newest entries not yet in the case. Returns how many."""
        source_name = (parsed.title or feed.title or "")[:SOURCE_NAME_MAX] or None
        created = 0
        # Oldest first, so the newest article is also the newest source in the case list.
        for entry in reversed(newest(parsed.entries, self._max_entries)):
            if entry.link is None:  # newest() only returns linked entries
                continue
            try:
                validate_url(entry.link)
                canonical = canonicalize(entry.link)
            except UrlNotAllowed:
                continue  # e.g. a link to a private address; never fetched
            now = utcnow()
            source_id = session.scalar(
                insert(Source)
                .values(
                    id=uuid.uuid4(),
                    case_id=feed.case_id,
                    feed_id=feed.id,
                    source_type=SourceType.RSS_ITEM.value,
                    retrieval_method=RetrievalMethod.RSS_FEED.value,
                    adapter=ADAPTER,
                    submitted_url=entry.link,
                    canonical_url=canonical,
                    title=entry.title,
                    source_name=source_name,
                    author=entry.author,
                    published_at=entry.published_at,
                    published_at_raw=entry.published_at_raw,
                    status=SourceStatus.PENDING.value,
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=[Source.case_id, Source.canonical_url],
                    index_where=Source.canonical_url.is_not(None),
                )
                .returning(Source.id)
            )
            if source_id is None:
                continue  # already in the case
            queue.enqueue(session, JobKind.FETCH_SOURCE, case_id=feed.case_id, source_id=source_id)
            created += 1
        return created

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None:
        feed = session.get(Feed, job.feed_id)
        if feed is None:
            return
        if not will_retry:
            feed.status = FeedStatus.FAILED.value
        feed.error_code = error.code
        feed.error_detail = error.detail or None
        feed.updated_at = utcnow()
