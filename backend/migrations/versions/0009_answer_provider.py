"""Record which provider answered a question, failed attempts, and the model's
reasoning (ADR-0007).

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("inquiry", sa.Column("llm_provider", sa.Text(), nullable=True))
    op.add_column(
        "inquiry",
        sa.Column("llm_attempts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("inquiry", sa.Column("reasoning", sa.Text(), nullable=True))
    # Every earlier answer came from the local Ollama model.
    op.execute("UPDATE inquiry SET llm_provider = 'ollama' WHERE llm_model IS NOT NULL")


def downgrade() -> None:
    op.drop_column("inquiry", "reasoning")
    op.drop_column("inquiry", "llm_attempts")
    op.drop_column("inquiry", "llm_provider")
