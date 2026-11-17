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
            text(
                "SELECT document_id FROM ingestion_job"
                " WHERE status = 'queued' AND kind = 'parse_document'"
            )
        ).scalars()
        assert list(queued) == [pending]


def test_0004_downgrade_keeps_feed_sources_and_drops_polls(clean_db: Engine) -> None:
    case_id, feed_id, source_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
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
                "INSERT INTO feed (id, case_id, submitted_url, canonical_url, status,"
                " created_at, updated_at) VALUES (:id, :case, 'https://x.example.org/rss',"
                " 'https://x.example.org/rss', 'active', now(), now())"
            ),
            {"id": feed_id, "case": case_id},
        )
        conn.execute(
            text(
                "INSERT INTO source (id, case_id, feed_id, source_type, retrieval_method,"
                " status, created_at, updated_at) VALUES (:id, :case, :feed, 'rss_item',"
                " 'rss_feed', 'pending', now(), now())"
            ),
            {"id": source_id, "case": case_id, "feed": feed_id},
        )
        conn.execute(
            text(
                "INSERT INTO ingestion_job (id, case_id, kind, feed_id, status, attempts,"
                " max_attempts, next_attempt_at, created_at) VALUES (:id, :case, 'poll_feed',"
                " :feed, 'queued', 0, 3, now(), now())"
            ),
            {"id": uuid.uuid4(), "case": case_id, "feed": feed_id},
        )

    run_migrations(clean_db, "0003", downgrade=True)

    try:
        with clean_db.connect() as conn:
            assert "feed" not in inspect(conn).get_table_names()
            assert conn.scalar(text("SELECT count(*) FROM ingestion_job")) == 0
            assert conn.scalar(text("SELECT source_type FROM source")) == "rss_item"
    finally:
        run_migrations(clean_db)
