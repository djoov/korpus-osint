"""Background job queue table (ADR-0006)."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, utcnow


class JobKind(StrEnum):
    FETCH_SOURCE = "fetch_source"
    PARSE_DOCUMENT = "parse_document"
    POLL_FEED = "poll_feed"
    INDEX_DOCUMENT = "index_document"
    ANSWER_INQUIRY = "answer_inquiry"
    DISCOVER_SEARCH = "discover_search"  # a slow discovery search (GDELT, OSINT_DESIGN.md §5)


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


DEFAULT_MAX_ATTEMPTS = 3


class IngestionJob(Base):
    __tablename__ = "ingestion_job"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    kind: Mapped[str] = mapped_column(Text)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source.id"))
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document.id"))
    feed_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("feed.id"))
    inquiry_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("inquiry.id"))
    discovery_search_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("discovery_search.id"))
    status: Mapped[str] = mapped_column(Text, default=JobStatus.QUEUED.value)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=DEFAULT_MAX_ATTEMPTS)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "kind IN ('fetch_source', 'parse_document', 'poll_feed', 'index_document',"
            " 'answer_inquiry', 'discover_search')",
            name="kind_valid",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')", name="status_valid"
        ),
        CheckConstraint(
            "(kind = 'fetch_source' AND source_id IS NOT NULL)"
            " OR (kind = 'parse_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
            " OR (kind = 'poll_feed' AND feed_id IS NOT NULL)"
            " OR (kind = 'index_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
            " OR (kind = 'answer_inquiry' AND inquiry_id IS NOT NULL)"
            " OR (kind = 'discover_search' AND discovery_search_id IS NOT NULL)",
            name="target_matches_kind",
        ),
        CheckConstraint("attempts >= 0 AND max_attempts >= 1", name="attempts_valid"),
        Index(None, "status", "next_attempt_at"),
        Index(None, "source_id", "created_at"),
        Index(None, "feed_id", "created_at"),
        Index(None, "inquiry_id"),
        Index(None, "discovery_search_id"),
    )
