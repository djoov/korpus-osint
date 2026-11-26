"""Source material: where content came from (`source`) and each captured copy (`document`).

See DATA_MODEL.md §4, §5.2, §5.3 and §5.9.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, column_property, deferred, mapped_column

from app.db.base import Base, utcnow


def _in(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


class SourceType(StrEnum):
    WEB_PAGE = "web_page"
    RSS_ITEM = "rss_item"
    NEWS_ARTICLE = "news_article"
    UPLOAD = "upload"
    WIKIDATA_ENTITY = "wikidata_entity"  # OSINT_DESIGN.md §6
    RDAP_RECORD = "rdap_record"  # OSINT_DESIGN.md §7 (Milestone 5B)


class RetrievalMethod(StrEnum):
    MANUAL_URL = "manual_url"
    RSS_FEED = "rss_feed"
    GDELT_API = "gdelt_api"
    UPLOAD = "upload"
    WIKIDATA_API = "wikidata_api"
    RDAP = "rdap"


class SourceStatus(StrEnum):
    PENDING = "pending"
    FETCHING = "fetching"
    CAPTURED = "captured"  # bytes stored; text extraction is tracked on the document
    FAILED = "failed"


class ParseStatus(StrEnum):
    PENDING = "pending"
    PARSED = "parsed"
    EMPTY = "empty"  # parsed, but no text (e.g. scanned PDF)
    FAILED = "failed"


class IndexStatus(StrEnum):
    NOT_INDEXED = "not_indexed"
    INDEXING = "indexing"
    INDEXED = "indexed"
    FAILED = "failed"


class Source(Base):
    __tablename__ = "source"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    source_type: Mapped[str] = mapped_column(Text)
    retrieval_method: Mapped[str] = mapped_column(Text)
    adapter: Mapped[str | None] = mapped_column(Text)
    submitted_url: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str | None] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    source_name: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at_raw: Mapped[str | None] = mapped_column(Text)
    original_filename: Mapped[str | None] = mapped_column(Text)
    # The feed that produced an `rss_item` source (DATA_MODEL.md §5.9 b).
    feed_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("feed.id"))
    # The discovery result the user added it from: how it was found (OSINT_DESIGN.md §9).
    discovery_result_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("discovery_result.id"))
    status: Mapped[str] = mapped_column(Text, default=SourceStatus.PENDING.value)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    first_collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("source_type", SourceType), name="source_type_valid"),
        CheckConstraint(_in("retrieval_method", RetrievalMethod), name="retrieval_method_valid"),
        CheckConstraint(_in("status", SourceStatus), name="status_valid"),
        Index(
            "uq_source_case_id_canonical_url",
            "case_id",
            "canonical_url",
            unique=True,
            postgresql_where=text("canonical_url IS NOT NULL"),
        ),
        Index(None, "case_id", "created_at"),
        Index(None, "feed_id"),
        Index(None, "discovery_result_id"),
    )


class Document(Base):
    __tablename__ = "document"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source.id"))
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    http_status: Mapped[int | None] = mapped_column(Integer)
    content_type: Mapped[str] = mapped_column(Text)
    byte_size: Mapped[int] = mapped_column(BigInteger)
    content_sha256: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text)
    parse_status: Mapped[str] = mapped_column(Text, default=ParseStatus.PENDING.value)
    parser: Mapped[str | None] = mapped_column(Text)
    parse_error: Mapped[str | None] = mapped_column(Text)
    # Deferred: can be megabytes; loaded only by the text endpoint and later the indexer.
    extracted_text: Mapped[str | None] = deferred(mapped_column(Text))
    text_sha256: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column(Integer)
    index_status: Mapped[str] = mapped_column(Text, default=IndexStatus.NOT_INDEXED.value)
    index_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        CheckConstraint(_in("parse_status", ParseStatus), name="parse_status_valid"),
        CheckConstraint(_in("index_status", IndexStatus), name="index_status_valid"),
        CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha256_hex"),
        CheckConstraint(
            "text_sha256 IS NULL OR text_sha256 ~ '^[0-9a-f]{64}$'", name="text_sha256_hex"
        ),
        CheckConstraint("byte_size >= 0", name="byte_size_non_negative"),
        Index(None, "source_id", "captured_at"),
        Index(None, "case_id", "content_sha256"),
    )


# Length of the extracted text without loading it (for listings).
Document.text_char_count = column_property(  # type: ignore[attr-defined]
    func.char_length(Document.__table__.c.extracted_text), deferred=False
)
