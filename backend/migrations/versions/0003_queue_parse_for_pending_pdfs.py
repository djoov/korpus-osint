"""Queue parsing for PDFs captured before the PDF parser existed (Milestone 2C).

In Milestone 2B a fetched PDF was stored with `parse_status = 'pending'` and no job.
This data migration gives each such document a `parse_document` job. No schema change.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-11
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO ingestion_job
            (id, case_id, kind, source_id, document_id, status, attempts, max_attempts,
             next_attempt_at, created_at)
        SELECT gen_random_uuid(), d.case_id, 'parse_document', d.source_id, d.id, 'queued',
               0, 3, now(), now()
        FROM document d
        WHERE d.content_type = 'application/pdf'
          AND d.parse_status = 'pending'
          AND NOT EXISTS (
              SELECT 1 FROM ingestion_job j
              WHERE j.document_id = d.id AND j.status IN ('queued', 'running')
          )
        """
    )


def downgrade() -> None:
    # The queued jobs are harmless after a downgrade: 0002's code has no handler for
    # them and fails them with `no_handler`. Nothing to undo in the schema.
    pass
