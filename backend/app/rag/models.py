"""Chunks and embeddings (DATA_MODEL.md §5.4-5.5) and inquiries (§5.6); RAG_DESIGN.md."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.db.base import Base, utcnow

# Dimension of `chunk_embedding.embedding`, verified for bge-m3 (RAG_DESIGN.md §1).
# Another dimension needs a migration; the configured dimension is checked against the
# column as it exists in the database (`embedding_column_dimension`).
EMBEDDING_DIMENSION = 1024


class Chunk(Base):
    __tablename__ = "chunk"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document.id"))
    # Denormalized from the document: retrieval filters by case before the vector search.
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    token_count: Mapped[int] = mapped_column(Integer)
    chunker: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        UniqueConstraint("document_id", "ordinal"),
        CheckConstraint("ordinal >= 0", name="ordinal_non_negative"),
        CheckConstraint(
            "char_start >= 0 AND char_end > char_start"
            " AND char_length(text) = char_end - char_start",
            name="offsets_match_text",
        ),
        CheckConstraint(
            "(page_start IS NULL AND page_end IS NULL)"
            " OR (page_start IS NOT NULL AND page_end IS NOT NULL"
            " AND page_start >= 1 AND page_end >= page_start)",
            name="pages_valid",
        ),
        CheckConstraint("token_count > 0", name="token_count_positive"),
        Index(None, "case_id"),
    )


class ChunkEmbedding(Base):
    __tablename__ = "chunk_embedding"

    # Embeddings are derived from their chunk: deleting a chunk deletes them.
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    model_digest: Mapped[str] = mapped_column(Text)
    dimension: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSION))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    __table_args__ = (
        CheckConstraint("dimension = vector_dims(embedding)", name="dimension_matches_vector"),
        CheckConstraint("model <> '' AND model_digest <> ''", name="model_named"),
    )


def embedding_column_dimension(session: Session) -> int | None:
    """Dimension of `chunk_embedding.embedding` as declared in the database, or None if
    the column does not exist (migrations not applied)."""
    return session.scalar(
        text(
            "SELECT a.atttypmod FROM pg_attribute a"
            " WHERE a.attrelid = to_regclass('chunk_embedding')"
            " AND a.attname = 'embedding' AND NOT a.attisdropped"
        )
    )


# --- Investigation chat (DATA_MODEL.md §5.6, RAG_DESIGN.md §10-13) ---------------------


class InquiryStatus(StrEnum):
    QUEUED = "queued"
    RETRIEVING = "retrieving"
    GENERATING = "generating"
    ANSWERED = "answered"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    FAILED = "failed"


class InsufficientReason(StrEnum):
    NO_INDEXED_SOURCES = "no_indexed_sources"
    BELOW_SCORE_FLOOR = "below_score_floor"
    MODEL_DECLINED = "model_declined"
    NO_VALID_CITATION = "no_valid_citation"
    UNSUPPORTED_CITATIONS = "unsupported_citations"


def _in(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(v.value) for v in values)})"


class Inquiry(Base):
    """One question and its generated answer. Analysis, never source material."""

    __tablename__ = "inquiry"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    case_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("investigation_case.id"))
    question: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default=InquiryStatus.QUEUED.value)
    insufficient_reason: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)
    # The model's text when it cited nothing valid: kept for transparency, not shown as an answer.
    uncited_output: Mapped[str | None] = mapped_column(Text)
    answer_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    dropped_citations: Mapped[int] = mapped_column(Integer, default=0)
    # One entry per cited sentence: offsets into `answer` (or `uncited_output`), the
    # excerpt numbers, the best similarity, and whether it reached the threshold.
    citation_checks: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    unsupported_citations: Mapped[int] = mapped_column(Integer, default=0)
    mixed_digests: Mapped[bool] = mapped_column(Boolean, default=False)
    # Who answered (ADR-0007): `ollama` (local) or a cloud provider such as `groq`.
    llm_provider: Mapped[str | None] = mapped_column(Text)
    llm_model: Mapped[str | None] = mapped_column(Text)
    llm_model_digest: Mapped[str | None] = mapped_column(Text)
    # Providers that failed before the one that answered: provider, model, error code.
    llm_attempts: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # A reasoning model's thinking before the answer, when the provider returns it.
    # Model output like the answer: not source material, never shown as evidence.
    reasoning: Mapped[str | None] = mapped_column(Text)
    embedding_model: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    retrieval_params: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(Text)
    error_detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(_in("status", InquiryStatus), name="status_valid"),
        CheckConstraint(
            "insufficient_reason IS NULL OR " + _in("insufficient_reason", InsufficientReason),
            name="insufficient_reason_valid",
        ),
        CheckConstraint("char_length(question) BETWEEN 1 AND 1000", name="question_length"),
        CheckConstraint("dropped_citations >= 0", name="dropped_citations_non_negative"),
        CheckConstraint("unsupported_citations >= 0", name="unsupported_citations_non_negative"),
        Index(None, "case_id", "created_at"),
    )


class InquiryExcerpt(Base):
    """An excerpt retrieved for an inquiry: given to the model or not, cited or not.

    The passage is copied (document, character range, page, text) so the citation stays
    traceable when the chunk is later replaced by re-indexing (`chunk_id` becomes NULL);
    the range points into the document's immutable extracted text.
    """

    __tablename__ = "inquiry_context"

    inquiry_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("inquiry.id", ondelete="CASCADE"), primary_key=True
    )
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)  # 1-based, [S<rank>]
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("chunk.id", ondelete="SET NULL"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("document.id"))
    source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source.id"))
    score: Mapped[float] = mapped_column(Float)
    in_prompt: Mapped[bool] = mapped_column(Boolean)
    cited: Mapped[bool] = mapped_column(Boolean, default=False)
    char_start: Mapped[int] = mapped_column(Integer)
    char_end: Mapped[int] = mapped_column(Integer)
    page: Mapped[int | None] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("rank >= 1", name="rank_positive"),
        CheckConstraint("NOT cited OR in_prompt", name="cited_only_if_given"),
        CheckConstraint(
            "char_start >= 0 AND char_end > char_start"
            " AND char_length(text) = char_end - char_start",
            name="offsets_match_text",
        ),
        Index(None, "chunk_id"),
    )
