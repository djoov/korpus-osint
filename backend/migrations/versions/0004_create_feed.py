"""Create feed; add source.feed_id and the poll_feed job kind (DATA_MODEL.md §5.9 a-b).

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_0002 = (
    "(kind = 'fetch_source' AND source_id IS NOT NULL)"
    " OR (kind = 'parse_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
)
_TARGETS_0004 = _TARGETS_0002 + " OR (kind = 'poll_feed' AND feed_id IS NOT NULL)"


def upgrade() -> None:
    op.create_table(
        "feed",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("submitted_url", sa.Text(), nullable=False),
        sa.Column("canonical_url", sa.Text(), nullable=False),
        sa.Column("final_url", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("site_url", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("etag", sa.Text(), nullable=True),
        sa.Column("last_modified", sa.Text(), nullable=True),
        sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_new_items", sa.Integer(), nullable=True),
        sa.Column("last_seen_items", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('active', 'failed')", name=op.f("ck_feed_status_valid")),
        sa.CheckConstraint(
            "(last_new_items IS NULL OR last_new_items >= 0)"
            " AND (last_seen_items IS NULL OR last_seen_items >= 0)",
            name=op.f("ck_feed_item_counts_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["case_id"], ["investigation_case.id"], name=op.f("fk_feed_case_id_investigation_case")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feed")),
    )
    op.create_index(
        "uq_feed_case_id_canonical_url", "feed", ["case_id", "canonical_url"], unique=True
    )
    op.create_index(op.f("ix_feed_case_id_created_at"), "feed", ["case_id", "created_at"])

    op.add_column("source", sa.Column("feed_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f("fk_source_feed_id_feed"), "source", "feed", ["feed_id"], ["id"])
    op.create_index(op.f("ix_source_feed_id"), "source", ["feed_id"])

    op.add_column("ingestion_job", sa.Column("feed_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_ingestion_job_feed_id_feed"), "ingestion_job", "feed", ["feed_id"], ["id"]
    )
    op.create_index(
        op.f("ix_ingestion_job_feed_id_created_at"), "ingestion_job", ["feed_id", "created_at"]
    )
    op.drop_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ingestion_job_kind_valid"),
        "ingestion_job",
        "kind IN ('fetch_source', 'parse_document', 'poll_feed')",
    )
    op.drop_constraint(op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", _TARGETS_0004
    )


def downgrade() -> None:
    # Feed polls cannot exist without the feed table. Sources collected from feeds stay
    # (as rss_item sources); only their link to the feed is dropped.
    op.execute("DELETE FROM ingestion_job WHERE kind = 'poll_feed'")
    op.drop_constraint(op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", _TARGETS_0002
    )
    op.drop_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ingestion_job_kind_valid"),
        "ingestion_job",
        "kind IN ('fetch_source', 'parse_document')",
    )
    op.drop_index(op.f("ix_ingestion_job_feed_id_created_at"), table_name="ingestion_job")
    op.drop_constraint(op.f("fk_ingestion_job_feed_id_feed"), "ingestion_job", type_="foreignkey")
    op.drop_column("ingestion_job", "feed_id")

    op.drop_index(op.f("ix_source_feed_id"), table_name="source")
    op.drop_constraint(op.f("fk_source_feed_id_feed"), "source", type_="foreignkey")
    op.drop_column("source", "feed_id")

    op.drop_index(op.f("ix_feed_case_id_created_at"), table_name="feed")
    op.drop_index("uq_feed_case_id_canonical_url", table_name="feed")
    op.drop_table("feed")
