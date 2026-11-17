"""Chunks of a document's text and their embeddings (DATA_MODEL.md §5.4-5.5, RAG_DESIGN.md §4)."""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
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
