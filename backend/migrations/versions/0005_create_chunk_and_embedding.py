"""Create the vector extension, chunk, chunk_embedding; add the index_document job kind.

RAG_DESIGN.md §4, DATA_MODEL.md §5.4-5.5. No approximate (HNSW) index: Phase 3 uses
exact cosine search filtered by case.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_0004 = (
    "(kind = 'fetch_source' AND source_id IS NOT NULL)"
    " OR (kind = 'parse_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
    " OR (kind = 'poll_feed' AND feed_id IS NOT NULL)"
)
_TARGETS_0005 = (
    _TARGETS_0004
    + " OR (kind = 'index_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
)
_KINDS_0004 = "kind IN ('fetch_source', 'parse_document', 'poll_feed')"
_KINDS_0005 = "kind IN ('fetch_source', 'parse_document', 'poll_feed', 'index_document')"


def _replace_job_checks(kinds: str, targets: str) -> None:
    op.drop_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", type_="check")
    op.create_check_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", kinds)
    op.drop_constraint(op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", targets
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "chunk",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("chunker", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ordinal >= 0", name=op.f("ck_chunk_ordinal_non_negative")),
        sa.CheckConstraint(
            "char_start >= 0 AND char_end > char_start"
            " AND char_length(text) = char_end - char_start",
            name=op.f("ck_chunk_offsets_match_text"),
        ),
        sa.CheckConstraint(
            "(page_start IS NULL AND page_end IS NULL)"
            " OR (page_start IS NOT NULL AND page_end IS NOT NULL"
            " AND page_start >= 1 AND page_end >= page_start)",
            name=op.f("ck_chunk_pages_valid"),
        ),
        sa.CheckConstraint("token_count > 0", name=op.f("ck_chunk_token_count_positive")),
        sa.ForeignKeyConstraint(
            ["document_id"], ["document.id"], name=op.f("fk_chunk_document_id_document")
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["investigation_case.id"], name=op.f("fk_chunk_case_id_investigation_case")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunk")),
        sa.UniqueConstraint("document_id", "ordinal", name=op.f("uq_chunk_document_id_ordinal")),
    )
    op.create_index(op.f("ix_chunk_case_id"), "chunk", ["case_id"])

    op.create_table(
        "chunk_embedding",
        sa.Column("chunk_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("model_digest", sa.Text(), nullable=False),
        sa.Column("dimension", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(1024), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "dimension = vector_dims(embedding)",
            name=op.f("ck_chunk_embedding_dimension_matches_vector"),
        ),
        sa.CheckConstraint(
            "model <> '' AND model_digest <> ''", name=op.f("ck_chunk_embedding_model_named")
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunk.id"],
            name=op.f("fk_chunk_embedding_chunk_id_chunk"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("chunk_id", "model", name=op.f("pk_chunk_embedding")),
    )

    _replace_job_checks(_KINDS_0005, _TARGETS_0005)


def downgrade() -> None:
    # Indexing jobs cannot exist under 0004's checks; indexes are derived data and are
    # rebuilt from extracted text after upgrading again.
    op.execute("DELETE FROM ingestion_job WHERE kind = 'index_document'")
    _replace_job_checks(_KINDS_0004, _TARGETS_0004)
    op.execute(
        "UPDATE document SET index_status = 'not_indexed', index_error = NULL"
        " WHERE index_status <> 'not_indexed'"
    )
    op.drop_table("chunk_embedding")
    op.drop_index(op.f("ix_chunk_case_id"), table_name="chunk")
    op.drop_table("chunk")
    op.execute("DROP EXTENSION IF EXISTS vector")
