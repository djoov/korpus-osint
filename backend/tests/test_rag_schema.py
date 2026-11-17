"""chunk / chunk_embedding schema and migration 0005 (RAG_DESIGN.md §4)."""

import math
import uuid

import pytest
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.exc import DataError, IntegrityError, StatementError
from sqlalchemy.orm import Session

from app.jobs import queue
from app.jobs.models import IngestionJob, JobKind
from app.rag.chunker import CHUNKER_NAME
from app.rag.models import EMBEDDING_DIMENSION, Chunk, ChunkEmbedding, embedding_column_dimension
from app.sources.models import Document
from tests.conftest import run_migrations
from tests.factories import make_case, make_document, make_source

DIGEST = "7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab"


def unit(index: int, dim: int = EMBEDDING_DIMENSION) -> list[float]:
    vector = [0.0] * dim
    vector[index] = 1.0
    return vector


def document(session: Session) -> Document:
    case = make_case(session)
    source = make_source(session, case.id)
    return make_document(session, source, parse_status="parsed")


def chunk(doc: Document, ordinal: int = 0, body: str = "Teks bagian.", **fields: object) -> Chunk:
    values: dict[str, object] = {
        "document_id": doc.id,
        "case_id": doc.case_id,
        "ordinal": ordinal,
        "text": body,
        "char_start": 0,
        "char_end": len(body),
        "token_count": 4,
        "chunker": CHUNKER_NAME,
    }
    return Chunk(**(values | fields))


def embedding(chunk_id: uuid.UUID, vector: list[float]) -> ChunkEmbedding:
    return ChunkEmbedding(
        chunk_id=chunk_id,
        model="bge-m3",
        model_digest=DIGEST,
        dimension=len(vector),
        embedding=vector,
    )


def test_column_dimension_is_read_from_the_database(db_session: Session) -> None:
    assert embedding_column_dimension(db_session) == EMBEDDING_DIMENSION == 1024


def test_embeddings_round_trip_and_rank_by_cosine_distance(db_session: Session) -> None:
    doc = document(db_session)
    near, far = chunk(doc, 0), chunk(doc, 1)
    db_session.add_all([near, far])
    db_session.flush()
    query = unit(0)
    close = [0.8, 0.6] + [0.0] * (EMBEDDING_DIMENSION - 2)
    db_session.add_all([embedding(near.id, close), embedding(far.id, unit(1))])
    db_session.commit()

    distance = ChunkEmbedding.embedding.cosine_distance(query)
    rows = db_session.execute(
        select(Chunk.ordinal, distance)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
        .where(Chunk.case_id == doc.case_id)
        .order_by(distance)
    ).all()

    assert [r[0] for r in rows] == [0, 1]
    assert math.isclose(rows[0][1], 0.2, abs_tol=1e-6)
    assert math.isclose(rows[1][1], 1.0, abs_tol=1e-6)
    stored = db_session.scalar(select(ChunkEmbedding.embedding).limit(1))
    assert len(stored) == EMBEDDING_DIMENSION


def test_a_vector_of_another_dimension_is_refused(db_session: Session) -> None:
    doc = document(db_session)
    c = chunk(doc)
    db_session.add(c)
    db_session.flush()
    db_session.add(embedding(c.id, unit(0, EMBEDDING_DIMENSION - 1)))
    with pytest.raises((DataError, StatementError), match="dimensions"):
        db_session.commit()


@pytest.mark.parametrize(
    "fields",
    [
        {"char_end": 5},  # offsets do not match the text length
        {"char_start": -1, "char_end": 11},
        {"ordinal": -1},
        {"token_count": 0},
        {"page_start": 2, "page_end": None},
        {"page_start": None, "page_end": 2},
        {"page_start": 0, "page_end": 0},
        {"page_start": 3, "page_end": 2},
    ],
)
def test_chunk_checks(db_session: Session, fields: dict[str, object]) -> None:
    db_session.add(chunk(document(db_session), **fields))
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_ordinal_is_unique_per_document(db_session: Session) -> None:
    doc = document(db_session)
    db_session.add_all([chunk(doc, 0), chunk(doc, 0)])
    with pytest.raises(IntegrityError, match="uq_chunk_document_id_ordinal"):
        db_session.commit()


def test_deleting_a_chunk_deletes_its_embeddings(db_session: Session) -> None:
    doc = document(db_session)
    c = chunk(doc)
    db_session.add(c)
    db_session.flush()
    db_session.add(embedding(c.id, unit(3)))
    db_session.commit()

    db_session.execute(delete(Chunk).where(Chunk.id == c.id))
    db_session.commit()

    assert db_session.scalar(select(func.count()).select_from(ChunkEmbedding)) == 0


def test_index_document_jobs_need_a_document(db_session: Session) -> None:
    doc = document(db_session)
    queue.enqueue(
        db_session,
        JobKind.INDEX_DOCUMENT,
        case_id=doc.case_id,
        source_id=doc.source_id,
        document_id=doc.id,
    )
    db_session.commit()
    assert db_session.scalar(select(IngestionJob.kind)) == "index_document"

    queue.enqueue(db_session, JobKind.INDEX_DOCUMENT, case_id=doc.case_id, source_id=doc.source_id)
    with pytest.raises(IntegrityError, match="target_matches_kind"):
        db_session.commit()


def test_0005_downgrade_removes_indexes_and_resets_status(clean_db: Engine) -> None:
    with Session(clean_db) as session:
        doc = document(session)
        doc.index_status = "indexed"
        c = chunk(doc)
        session.add(c)
        session.flush()
        session.add(embedding(c.id, unit(0)))
        queue.enqueue(
            session,
            JobKind.INDEX_DOCUMENT,
            case_id=doc.case_id,
            source_id=doc.source_id,
            document_id=doc.id,
        )
        session.commit()

    run_migrations(clean_db, "0004", downgrade=True)
    try:
        with Session(clean_db) as session:
            assert embedding_column_dimension(session) is None
            tables = session.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).all()
            assert "chunk" not in tables and "chunk_embedding" not in tables
            assert session.scalar(text("SELECT count(*) FROM ingestion_job")) == 0
            assert session.scalar(text("SELECT index_status FROM document")) == "not_indexed"
            assert (
                session.scalar(text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'"))
                == 0
            )
    finally:
        run_migrations(clean_db)
