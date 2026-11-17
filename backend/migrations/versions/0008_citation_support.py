"""Record whether cited passages support the sentences that cite them (RAG_DESIGN.md §12).

Adds inquiry.citation_checks and inquiry.unsupported_citations, and the insufficient
reason `unsupported_citations`.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REASONS_0007 = "'no_indexed_sources', 'below_score_floor', 'model_declined', 'no_valid_citation'"
_REASONS_0008 = _REASONS_0007 + ", 'unsupported_citations'"


def _reasons(values: str) -> None:
    op.drop_constraint(op.f("ck_inquiry_insufficient_reason_valid"), "inquiry", type_="check")
    op.create_check_constraint(
        op.f("ck_inquiry_insufficient_reason_valid"),
        "inquiry",
        f"insufficient_reason IS NULL OR insufficient_reason IN ({values})",
    )


def upgrade() -> None:
    op.add_column(
        "inquiry",
        sa.Column("citation_checks", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "inquiry",
        sa.Column(
            "unsupported_citations", sa.Integer(), nullable=False, server_default=sa.text("0")
        ),
    )
    op.alter_column("inquiry", "unsupported_citations", server_default=None)
    op.create_check_constraint(
        op.f("ck_inquiry_unsupported_citations_non_negative"),
        "inquiry",
        "unsupported_citations >= 0",
    )
    _reasons(_REASONS_0008)


def downgrade() -> None:
    # Answers judged unsupported become "no valid citation", the closest earlier reason.
    op.execute(
        "UPDATE inquiry SET insufficient_reason = 'no_valid_citation'"
        " WHERE insufficient_reason = 'unsupported_citations'"
    )
    _reasons(_REASONS_0007)
    op.drop_constraint(
        op.f("ck_inquiry_unsupported_citations_non_negative"), "inquiry", type_="check"
    )
    op.drop_column("inquiry", "unsupported_citations")
    op.drop_column("inquiry", "citation_checks")
