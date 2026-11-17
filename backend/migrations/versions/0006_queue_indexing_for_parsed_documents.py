"""Queue indexing for documents whose text was extracted before Phase 3B (RAG_DESIGN.md §5).

Data only. Each parsed, not yet indexed document gets an `index_document` job and is
marked `indexing`, exactly as extraction does from now on. Older captures are queued
first, so when two captures of a source have the same text the earlier one is indexed
and the later one is skipped by the same-text rule.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        WITH todo AS (
            SELECT d.id, d.case_id, d.source_id,
                   row_number() OVER (ORDER BY d.captured_at, d.id) AS n
            FROM document d
            WHERE d.parse_status = 'parsed'
              AND d.index_status = 'not_indexed'
              AND NOT EXISTS (
                  SELECT 1 FROM ingestion_job j
                  WHERE j.document_id = d.id AND j.kind = 'index_document'
                    AND j.status IN ('queued', 'running')
              )
        ), queued AS (
            INSERT INTO ingestion_job
                (id, case_id, kind, source_id, document_id, status, attempts, max_attempts,
                 next_attempt_at, created_at)
            SELECT gen_random_uuid(), case_id, 'index_document', source_id, id, 'queued',
                   0, 3, now() + n * interval '1 millisecond', now()
            FROM todo
            RETURNING document_id
        )
        UPDATE document SET index_status = 'indexing', index_error = NULL, updated_at = now()
        WHERE id IN (SELECT document_id FROM queued)
        """
    )


def downgrade() -> None:
    # Unstarted backfill jobs are withdrawn; documents they had not reached go back to
    # not_indexed. Finished indexes stay: 0005's schema holds them.
    op.execute(
        """
        WITH withdrawn AS (
            DELETE FROM ingestion_job
            WHERE kind = 'index_document' AND status = 'queued' AND attempts = 0
            RETURNING document_id
        )
        UPDATE document SET index_status = 'not_indexed'
        WHERE id IN (SELECT document_id FROM withdrawn) AND index_status = 'indexing'
        """
    )
