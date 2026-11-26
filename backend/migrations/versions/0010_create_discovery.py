"""Discovery searches and results; Wikidata and RDAP source types; source.discovery_result_id
(OSINT_DESIGN.md §9).

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TYPES_0002 = "'web_page', 'rss_item', 'news_article', 'upload'"
_METHODS_0002 = "'manual_url', 'rss_feed', 'gdelt_api', 'upload'"
_TYPES_0010 = _TYPES_0002 + ", 'wikidata_entity', 'rdap_record'"
_METHODS_0010 = _METHODS_0002 + ", 'wikidata_api', 'rdap'"


def _source_checks(types: str, methods: str) -> None:
    op.drop_constraint(op.f("ck_source_source_type_valid"), "source", type_="check")
    op.create_check_constraint(
        op.f("ck_source_source_type_valid"), "source", f"source_type IN ({types})"
    )
    op.drop_constraint(op.f("ck_source_retrieval_method_valid"), "source", type_="check")
    op.create_check_constraint(
        op.f("ck_source_retrieval_method_valid"), "source", f"retrieval_method IN ({methods})"
    )


def upgrade() -> None:
    op.create_table(
        "discovery_search",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("adapter", sa.Text(), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("result_count", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "provider IN ('wikidata', 'rdap', 'gdelt')",
            name=op.f("ck_discovery_search_provider_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_discovery_search_status_valid"),
        ),
        sa.CheckConstraint(
            "result_count IS NULL OR result_count >= 0",
            name=op.f("ck_discovery_search_result_count_non_negative"),
        ),
        sa.CheckConstraint(
            "char_length(query) BETWEEN 1 AND 300", name=op.f("ck_discovery_search_query_length")
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["investigation_case.id"],
            name=op.f("fk_discovery_search_case_id_investigation_case"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discovery_search")),
    )
    op.create_index(
        op.f("ix_discovery_search_case_id_created_at"),
        "discovery_search",
        ["case_id", "created_at"],
    )

    op.create_table(
        "discovery_result",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("search_id", sa.Uuid(), nullable=False),
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("rank >= 1", name=op.f("ck_discovery_result_rank_positive")),
        sa.ForeignKeyConstraint(
            ["search_id"],
            ["discovery_search.id"],
            name=op.f("fk_discovery_result_search_id_discovery_search"),
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["investigation_case.id"],
            name=op.f("fk_discovery_result_case_id_investigation_case"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_discovery_result")),
        sa.UniqueConstraint("search_id", "rank", name=op.f("uq_discovery_result_search_id_rank")),
    )
    op.create_index(op.f("ix_discovery_result_case_id_url"), "discovery_result", ["case_id", "url"])

    op.add_column("source", sa.Column("discovery_result_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_source_discovery_result_id_discovery_result"),
        "source",
        "discovery_result",
        ["discovery_result_id"],
        ["id"],
    )
    op.create_index(op.f("ix_source_discovery_result_id"), "source", ["discovery_result_id"])
    _source_checks(_TYPES_0010, _METHODS_0010)


def downgrade() -> None:
    # Sources from Wikidata or RDAP have no representation before this revision, and
    # deleting them would also delete the evidence of answers that cite them. Refuse.
    conn = op.get_bind()
    count = conn.scalar(
        sa.text("SELECT count(*) FROM source WHERE retrieval_method IN ('wikidata_api', 'rdap')")
    )
    if count:
        raise RuntimeError(
            f"{count} source(s) came from Wikidata or RDAP; downgrading below 0010 would"
            " lose them. Remove them first if that is really intended."
        )
    _source_checks(_TYPES_0002, _METHODS_0002)
    op.drop_index(op.f("ix_source_discovery_result_id"), table_name="source")
    op.drop_constraint(
        op.f("fk_source_discovery_result_id_discovery_result"), "source", type_="foreignkey"
    )
    op.drop_column("source", "discovery_result_id")
    op.drop_index(op.f("ix_discovery_result_case_id_url"), table_name="discovery_result")
    op.drop_table("discovery_result")
    op.drop_index(op.f("ix_discovery_search_case_id_created_at"), table_name="discovery_search")
    op.drop_table("discovery_search")
