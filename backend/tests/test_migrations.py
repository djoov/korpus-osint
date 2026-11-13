"""Migrations must round-trip and match the ORM models."""

import uuid

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from app.db.base import Base
from tests.conftest import run_migrations


def test_models_match_migrations(db_engine: Engine) -> None:
    with db_engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)

    assert diff == []


def test_downgrade_to_base_and_upgrade_again(db_engine: Engine) -> None:
    run_migrations(db_engine, "base", downgrade=True)
    assert "investigation_case" not in inspect(db_engine).get_table_names()

    run_migrations(db_engine)
    assert "investigation_case" in inspect(db_engine).get_table_names()


def test_0003_queues_parsing_for_pending_pdfs(clean_db: Engine) -> None:
    run_migrations(clean_db, "0002", downgrade=True)
    case_id, source_id = uuid.uuid4(), uuid.uuid4()
    pending, parsed, html, busy = (uuid.uuid4() for _ in range(4))
    with clean_db.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO investigation_case (id, title, status, created_at, updated_at)"
                " VALUES (:id, 't', 'active', now(), now())"
            ),
            {"id": case_id},
        )
        conn.execute(
            text(
                "INSERT INTO source (id, case_id, source_type, retrieval_method, status,"
                " created_at, updated_at) VALUES (:id, :case, 'web_page', 'manual_url',"
                " 'captured', now(), now())"
            ),
            {"id": source_id, "case": case_id},
        )
        for doc_id, content_type, parse_status in (
            (pending, "application/pdf", "pending"),
            (parsed, "application/pdf", "parsed"),
            (html, "text/html", "pending"),
            (busy, "application/pdf", "pending"),
        ):
            conn.execute(
                text(
                    "INSERT INTO document (id, source_id, case_id, captured_at, content_type,"
                    " byte_size, content_sha256, storage_key, parse_status, index_status,"
                    " created_at, updated_at) VALUES (:id, :source, :case, now(), :ct, 1,"
                    " :sha, 'k', :ps, 'not_indexed', now(), now())"
                ),
                {
                    "id": doc_id,
                    "source": source_id,
                    "case": case_id,
                    "ct": content_type,
                    "sha": "0" * 64,
                    "ps": parse_status,
                },
            )
        conn.execute(
            text(
                "INSERT INTO ingestion_job (id, case_id, kind, source_id, document_id, status,"
                " attempts, max_attempts, next_attempt_at, created_at) VALUES (:id, :case,"
                " 'parse_document', :source, :doc, 'running', 1, 3, now(), now())"
            ),
            {"id": uuid.uuid4(), "case": case_id, "source": source_id, "doc": busy},
        )

    run_migrations(clean_db)

    with clean_db.connect() as conn:
        queued = conn.execute(
            text("SELECT document_id FROM ingestion_job WHERE status = 'queued'")
        ).scalars()
        assert list(queued) == [pending]
