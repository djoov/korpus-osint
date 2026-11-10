"""Create investigation_case (DATA_MODEL.md §5.1).

Revision ID: 0001
Revises:
Create Date: 2026-11-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "investigation_case",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("objective", sa.Text(), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'archived')", name=op.f("ck_investigation_case_status_valid")
        ),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 200", name=op.f("ck_investigation_case_title_length")
        ),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name=op.f("ck_investigation_case_archived_at_matches_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigation_case")),
    )
    op.create_index(
        op.f("ix_investigation_case_status_updated_at"),
        "investigation_case",
        ["status", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_investigation_case_status_updated_at"), table_name="investigation_case")
    op.drop_table("investigation_case")
