"""Create source, document, ingestion_job (DATA_MODEL.md §5.2, §5.3; ADR-0006).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "source",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("retrieval_method", sa.Text(), nullable=False),
        sa.Column("adapter", sa.Text(), nullable=True),
        sa.Column("submitted_url", sa.Text(), nullable=True),
        sa.Column("canonical_url", sa.Text(), nullable=True),
        sa.Column("final_url", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("source_name", sa.Text(), nullable=True),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at_raw", sa.Text(), nullable=True),
        sa.Column("original_filename", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("first_collected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "retrieval_method IN ('manual_url', 'rss_feed', 'gdelt_api', 'upload')",
            name=op.f("ck_source_retrieval_method_valid"),
        ),
        sa.CheckConstraint(
            "source_type IN ('web_page', 'rss_item', 'news_article', 'upload')",
            name=op.f("ck_source_source_type_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'fetching', 'captured', 'failed')",
            name=op.f("ck_source_status_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["investigation_case.id"],
            name=op.f("fk_source_case_id_investigation_case"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source")),
    )
    op.create_index(
        op.f("ix_source_case_id_created_at"), "source", ["case_id", "created_at"], unique=False
    )
    op.create_index(
        "uq_source_case_id_canonical_url",
        "source",
        ["case_id", "canonical_url"],
        unique=True,
        postgresql_where=sa.text("canonical_url IS NOT NULL"),
    )
    op.create_table(
        "document",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("content_sha256", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("parse_status", sa.Text(), nullable=False),
        sa.Column("parser", sa.Text(), nullable=True),
        sa.Column("parse_error", sa.Text(), nullable=True),
        sa.Column("extracted_text", sa.Text(), nullable=True),
        sa.Column("text_sha256", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("index_status", sa.Text(), nullable=False),
        sa.Column("index_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_document_content_sha256_hex")
        ),
        sa.CheckConstraint(
            "index_status IN ('not_indexed', 'indexing', 'indexed', 'failed')",
            name=op.f("ck_document_index_status_valid"),
        ),
        sa.CheckConstraint(
            "parse_status IN ('pending', 'parsed', 'empty', 'failed')",
            name=op.f("ck_document_parse_status_valid"),
        ),
        sa.CheckConstraint(
            "text_sha256 IS NULL OR text_sha256 ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_document_text_sha256_hex"),
        ),
        sa.CheckConstraint("byte_size >= 0", name=op.f("ck_document_byte_size_non_negative")),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["investigation_case.id"],
            name=op.f("fk_document_case_id_investigation_case"),
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"], name=op.f("fk_document_source_id_source")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document")),
    )
    op.create_index(
        op.f("ix_document_case_id_content_sha256"),
        "document",
        ["case_id", "content_sha256"],
        unique=False,
    )
    op.create_index(
        op.f("ix_document_source_id_captured_at"),
        "document",
        ["source_id", "captured_at"],
        unique=False,
    )
    op.create_table(
        "ingestion_job",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("document_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'fetch_source' AND source_id IS NOT NULL)"
            " OR (kind = 'parse_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)",
            name=op.f("ck_ingestion_job_target_matches_kind"),
        ),
        sa.CheckConstraint(
            "kind IN ('fetch_source', 'parse_document')", name=op.f("ck_ingestion_job_kind_valid")
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_ingestion_job_status_valid"),
        ),
        sa.CheckConstraint(
            "attempts >= 0 AND max_attempts >= 1", name=op.f("ck_ingestion_job_attempts_valid")
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["investigation_case.id"],
            name=op.f("fk_ingestion_job_case_id_investigation_case"),
        ),
        sa.ForeignKeyConstraint(
            ["document_id"], ["document.id"], name=op.f("fk_ingestion_job_document_id_document")
        ),
        sa.ForeignKeyConstraint(
            ["source_id"], ["source.id"], name=op.f("fk_ingestion_job_source_id_source")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_job")),
    )
    op.create_index(
        op.f("ix_ingestion_job_source_id_created_at"),
        "ingestion_job",
        ["source_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ingestion_job_status_next_attempt_at"),
        "ingestion_job",
        ["status", "next_attempt_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_ingestion_job_status_next_attempt_at"), table_name="ingestion_job")
    op.drop_index(op.f("ix_ingestion_job_source_id_created_at"), table_name="ingestion_job")
    op.drop_table("ingestion_job")
    op.drop_index(op.f("ix_document_source_id_captured_at"), table_name="document")
    op.drop_index(op.f("ix_document_case_id_content_sha256"), table_name="document")
    op.drop_table("document")
    op.drop_index(
        "uq_source_case_id_canonical_url",
        table_name="source",
        postgresql_where=sa.text("canonical_url IS NOT NULL"),
    )
    op.drop_index(op.f("ix_source_case_id_created_at"), table_name="source")
    op.drop_table("source")
