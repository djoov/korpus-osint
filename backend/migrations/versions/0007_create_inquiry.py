"""Create inquiry and inquiry_context; add ingestion_job.inquiry_id and answer_inquiry.

DATA_MODEL.md §5.6, RAG_DESIGN.md §12-13.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_0005 = (
    "(kind = 'fetch_source' AND source_id IS NOT NULL)"
    " OR (kind = 'parse_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
    " OR (kind = 'poll_feed' AND feed_id IS NOT NULL)"
    " OR (kind = 'index_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
)
_TARGETS_0007 = _TARGETS_0005 + " OR (kind = 'answer_inquiry' AND inquiry_id IS NOT NULL)"
_KINDS_0005 = "kind IN ('fetch_source', 'parse_document', 'poll_feed', 'index_document')"
_KINDS_0007 = (
    "kind IN ('fetch_source', 'parse_document', 'poll_feed', 'index_document', 'answer_inquiry')"
)
_STATUSES = "'queued', 'retrieving', 'generating', 'answered', 'insufficient_evidence', 'failed'"
_REASONS = "'no_indexed_sources', 'below_score_floor', 'model_declined', 'no_valid_citation'"


def _replace_job_checks(kinds: str, targets: str) -> None:
    op.drop_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", type_="check")
    op.create_check_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", kinds)
    op.drop_constraint(op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", targets
    )


def upgrade() -> None:
    op.create_table(
        "inquiry",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("insufficient_reason", sa.Text(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("uncited_output", sa.Text(), nullable=True),
        sa.Column("answer_truncated", sa.Boolean(), nullable=False),
        sa.Column("dropped_citations", sa.Integer(), nullable=False),
        sa.Column("mixed_digests", sa.Boolean(), nullable=False),
        sa.Column("llm_model", sa.Text(), nullable=True),
        sa.Column("llm_model_digest", sa.Text(), nullable=True),
        sa.Column("embedding_model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("retrieval_params", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"status IN ({_STATUSES})", name=op.f("ck_inquiry_status_valid")),
        sa.CheckConstraint(
            f"insufficient_reason IS NULL OR insufficient_reason IN ({_REASONS})",
            name=op.f("ck_inquiry_insufficient_reason_valid"),
        ),
        sa.CheckConstraint(
            "char_length(question) BETWEEN 1 AND 1000", name=op.f("ck_inquiry_question_length")
        ),
        sa.CheckConstraint(
            "dropped_citations >= 0", name=op.f("ck_inquiry_dropped_citations_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["investigation_case.id"],
            name=op.f("fk_inquiry_case_id_investigation_case"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inquiry")),
    )
    op.create_index(op.f("ix_inquiry_case_id_created_at"), "inquiry", ["case_id", "created_at"])

    op.create_table(
        "inquiry_context",
        sa.Column("inquiry_id", sa.Uuid(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("chunk_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("in_prompt", sa.Boolean(), nullable=False),
        sa.Column("cited", sa.Boolean(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=False),
        sa.Column("char_end", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.CheckConstraint("rank >= 1", name=op.f("ck_inquiry_context_rank_positive")),
        sa.CheckConstraint(
            "NOT cited OR in_prompt", name=op.f("ck_inquiry_context_cited_only_if_given")
        ),
        sa.CheckConstraint(
            "char_start >= 0 AND char_end > char_start"
            " AND char_length(text) = char_end - char_start",
            name=op.f("ck_inquiry_context_offsets_match_text"),
        ),
        sa.ForeignKeyConstraint(
            ["inquiry_id"],
            ["inquiry.id"],
            name=op.f("fk_inquiry_context_inquiry_id_inquiry"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["chunk.id"],
            name=op.f("fk_inquiry_context_chunk_id_chunk"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["document.id"], name=op.f("fk_inquiry_context_document_id_document")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"], name=op.f("fk_inquiry_context_source_id_source")
        ),
        sa.PrimaryKeyConstraint("inquiry_id", "rank", name=op.f("pk_inquiry_context")),
    )
    op.create_index(op.f("ix_inquiry_context_chunk_id"), "inquiry_context", ["chunk_id"])

    op.add_column("ingestion_job", sa.Column("inquiry_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_ingestion_job_inquiry_id_inquiry"),
        "ingestion_job",
        "inquiry",
        ["inquiry_id"],
        ["id"],
    )
    op.create_index(op.f("ix_ingestion_job_inquiry_id"), "ingestion_job", ["inquiry_id"])
    _replace_job_checks(_KINDS_0007, _TARGETS_0007)


def downgrade() -> None:
    # Questions and answers are analysis records; downgrading below 0007 discards them.
    op.execute("DELETE FROM ingestion_job WHERE kind = 'answer_inquiry'")
    _replace_job_checks(_KINDS_0005, _TARGETS_0005)
    op.drop_index(op.f("ix_ingestion_job_inquiry_id"), table_name="ingestion_job")
    op.drop_constraint(
        op.f("fk_ingestion_job_inquiry_id_inquiry"), "ingestion_job", type_="foreignkey"
    )
    op.drop_column("ingestion_job", "inquiry_id")
    op.drop_index(op.f("ix_inquiry_context_chunk_id"), table_name="inquiry_context")
    op.drop_table("inquiry_context")
    op.drop_index(op.f("ix_inquiry_case_id_created_at"), table_name="inquiry")
    op.drop_table("inquiry")
