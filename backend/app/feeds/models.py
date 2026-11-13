"""Registered RSS/Atom feeds (DATA_MODEL.md §5.9 a).

A feed belongs to one case. Polling it turns its newest entries into `rss_item` sources
(`source.feed_id`); the feed row itself only keeps polling state.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, utcnow


class FeedStatus(StrEnum):
    ACTIVE = "active"
    FAILED = "failed"  # the last poll failed; the user can poll again


class Feed(Base):
    __tablename__ = "feed"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    submitted_url: Mapped[str] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    site_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=FeedStatus.ACTIVE.value)
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_new_items: Mapped[int | None] = mapped_column(Integer)
    last_seen_items: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        CheckConstraint("status IN ('active', 'failed')", name="status_valid"),
        CheckConstraint(
            "(last_new_items IS NULL OR last_new_items >= 0)"
            " AND (last_seen_items IS NULL OR last_seen_items >= 0)",
            name="item_counts_non_negative",
        ),
        Index("uq_feed_case_id_canonical_url", "case_id", "canonical_url", unique=True),
        Index(None, "case_id", "created_at"),
    )
