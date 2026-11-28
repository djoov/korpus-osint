"""discovery_search.attempt_log: the tries of a background search, for its progress view.

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "discovery_search",
        sa.Column(
            "attempt_log",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    # The ORM supplies the value from now on; the default only filled existing rows.
    op.alter_column("discovery_search", "attempt_log", server_default=None)


def downgrade() -> None:
    op.drop_column("discovery_search", "attempt_log")
