"""The discover_search job kind and ingestion_job.discovery_search_id (OSINT_DESIGN.md §5,
§14): GDELT searches run in the background.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TARGETS_0007 = (
    "(kind = 'fetch_source' AND source_id IS NOT NULL)"
    " OR (kind = 'parse_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
    " OR (kind = 'poll_feed' AND feed_id IS NOT NULL)"
    " OR (kind = 'index_document' AND source_id IS NOT NULL AND document_id IS NOT NULL)"
    " OR (kind = 'answer_inquiry' AND inquiry_id IS NOT NULL)"
)
_TARGETS_0011 = _TARGETS_0007 + " OR (kind = 'discover_search' AND discovery_search_id IS NOT NULL)"
_KINDS_0007 = (
    "kind IN ('fetch_source', 'parse_document', 'poll_feed', 'index_document', 'answer_inquiry')"
)
_KINDS_0011 = (
    "kind IN ('fetch_source', 'parse_document', 'poll_feed', 'index_document',"
    " 'answer_inquiry', 'discover_search')"
)


def _replace_job_checks(kinds: str, targets: str) -> None:
    op.drop_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", type_="check")
    op.create_check_constraint(op.f("ck_ingestion_job_kind_valid"), "ingestion_job", kinds)
    op.drop_constraint(op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", type_="check")
    op.create_check_constraint(
        op.f("ck_ingestion_job_target_matches_kind"), "ingestion_job", targets
    )


def upgrade() -> None:
    op.add_column("ingestion_job", sa.Column("discovery_search_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_ingestion_job_discovery_search_id_discovery_search"),
        "ingestion_job",
        "discovery_search",
        ["discovery_search_id"],
        ["id"],
    )
    op.create_index(
        op.f("ix_ingestion_job_discovery_search_id"), "ingestion_job", ["discovery_search_id"]
    )
    _replace_job_checks(_KINDS_0011, _TARGETS_0011)


def downgrade() -> None:
    # Background searches cannot be represented before this revision. A search still
    # waiting for its job is marked failed, so the collection log stays truthful.
    op.execute(
        "UPDATE discovery_search SET status = 'failed', error_code = 'abandoned',"
        " error_detail = 'Korpus was downgraded before the search ran.', finished_at = now()"
        " WHERE status IN ('queued', 'running')"
    )
    op.execute("DELETE FROM ingestion_job WHERE kind = 'discover_search'")
    _replace_job_checks(_KINDS_0007, _TARGETS_0007)
    op.drop_index(op.f("ix_ingestion_job_discovery_search_id"), table_name="ingestion_job")
    op.drop_constraint(
        op.f("fk_ingestion_job_discovery_search_id_discovery_search"),
        "ingestion_job",
        type_="foreignkey",
    )
    op.drop_column("ingestion_job", "discovery_search_id")
