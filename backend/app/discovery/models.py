"""Discovery searches and their results: the collection log (OSINT_DESIGN.md §9).

A result is a candidate, not a source and not evidence (DATA_MODEL.md §4). When the user
adds one, the new source points back to it through `source.discovery_result_id`.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, utcnow


def _in(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


class Provider(StrEnum):
    WIKIDATA = "wikidata"
    RDAP = "rdap"  # Milestone 5B
    GDELT = "gdelt"  # Milestone 5C


class SearchStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class DiscoverySearch(Base):
    __tablename__ = "discovery_search"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    provider: Mapped[str] = mapped_column(Text)
    adapter: Mapped[str] = mapped_column(Text)  # name/version, e.g. "wikidata/0.1"
    # Stored locally as the provenance of added sources; never written to logs.
    query: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(Text, default=SearchStatus.QUEUED.value)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    result_count: Mapped[int | None] = mapped_column(Integer)
    # Searches that run as jobs (GDELT): one entry per try, so the interface can show what
    # happened and what is happening now (`app/discovery/jobs.py`). No query text in it.
    attempt_log: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_in("provider", Provider), name="provider_valid"),
        CheckConstraint(_in("status", SearchStatus), name="status_valid"),
        CheckConstraint(
            "result_count IS NULL OR result_count >= 0", name="result_count_non_negative"
        ),
        CheckConstraint("char_length(query) BETWEEN 1 AND 300", name="query_length"),
        Index(None, "case_id", "created_at"),
    )


class DiscoveryResult(Base):
    __tablename__ = "discovery_result"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    search_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("discovery_search.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    rank: Mapped[int] = mapped_column(Integer)  # 1 = first in the provider's answer
    # The provider's identifier: a Wikidata Q-ID, later a domain, IP, or article URL.
    external_id: Mapped[str] = mapped_column(Text)
    # Canonical URL the result has as a source; also how "already in the case" is found.
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    # Only fields the provider returned, e.g. a description or GDELT's `seendate`.
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        CheckConstraint("rank >= 1", name="rank_positive"),
        UniqueConstraint("search_id", "rank"),
        Index(None, "case_id", "url"),
    )
