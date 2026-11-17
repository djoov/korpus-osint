"""Case-scoped retrieval (RAG_DESIGN.md §10).

Exact cosine search, filtered by case first, over the latest indexed capture of each
source and over embeddings of the configured model only. At most `per_source` excerpts
come from one source, so a long document cannot crowd out the others. No approximate
index: at MVP sizes an exact scan takes milliseconds and never misses a passage.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.rag.models import EMBEDDING_DIMENSION


@dataclass(frozen=True)
class Excerpt:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    source_id: uuid.UUID
    text: str
    char_start: int
    char_end: int
    page: int | None
    token_count: int
    score: float  # cosine similarity, 1 = same direction
    source_title: str | None
    source_name: str | None
    source_url: str | None
    original_filename: str | None
    published_at: datetime | None
    captured_at: datetime


@dataclass(frozen=True)
class Retrieval:
    excerpts: list[Excerpt]  # best first
    indexed_sources: int  # sources in the case with an indexed capture
    digests: set[str]  # model digests among the searched embeddings


# Every query starts from the latest indexed capture of each source in the case. The
# common table expression is repeated so that each query is one literal SQL string.
_SEARCH = text(
    """
    WITH latest AS (
        SELECT DISTINCT ON (d.source_id) d.id, d.source_id, d.captured_at
        FROM document d
        WHERE d.case_id = :case_id AND d.index_status = 'indexed'
        ORDER BY d.source_id, d.captured_at DESC, d.id
    ),
    scored AS (
        SELECT c.id AS chunk_id, c.document_id, latest.source_id, c.text, c.char_start,
               c.char_end, c.page_start AS page, c.token_count, latest.captured_at,
               e.embedding <=> :query AS distance,
               row_number() OVER (
                   PARTITION BY latest.source_id ORDER BY e.embedding <=> :query, c.id
               ) AS nth_in_source
        FROM chunk c
        JOIN latest ON latest.id = c.document_id
        JOIN chunk_embedding e ON e.chunk_id = c.id AND e.model = :model
        WHERE c.case_id = :case_id
    )
    SELECT scored.*, s.title, s.source_name, s.submitted_url, s.original_filename,
           s.published_at
    FROM scored JOIN source s ON s.id = scored.source_id
    WHERE nth_in_source <= :per_source
    ORDER BY distance, chunk_id
    LIMIT :top_k
    """
).bindparams(bindparam("query", type_=Vector(EMBEDDING_DIMENSION)))

_SEARCHED_DIGESTS = text(
    """
    WITH latest AS (
        SELECT DISTINCT ON (d.source_id) d.id, d.source_id, d.captured_at
        FROM document d
        WHERE d.case_id = :case_id AND d.index_status = 'indexed'
        ORDER BY d.source_id, d.captured_at DESC, d.id
    )
    SELECT DISTINCT e.model_digest
    FROM chunk c
    JOIN latest ON latest.id = c.document_id
    JOIN chunk_embedding e ON e.chunk_id = c.id AND e.model = :model
    """
)

_INDEXED_SOURCES = text(
    """
    WITH latest AS (
        SELECT DISTINCT ON (d.source_id) d.id, d.source_id, d.captured_at
        FROM document d
        WHERE d.case_id = :case_id AND d.index_status = 'indexed'
        ORDER BY d.source_id, d.captured_at DESC, d.id
    )
    SELECT count(*) FROM latest
    """
)


def retrieve(
    session: Session,
    case_id: uuid.UUID,
    query_vector: list[float],
    *,
    model: str,
    top_k: int,
    per_source: int,
) -> Retrieval:
    params = {"case_id": case_id, "model": model}
    rows = session.execute(
        _SEARCH,
        params | {"query": query_vector, "per_source": per_source, "top_k": top_k},
    ).all()
    excerpts = [
        Excerpt(
            chunk_id=r.chunk_id,
            document_id=r.document_id,
            source_id=r.source_id,
            text=r.text,
            char_start=r.char_start,
            char_end=r.char_end,
            page=r.page,
            token_count=r.token_count,
            score=1.0 - float(r.distance),
            source_title=r.title,
            source_name=r.source_name,
            source_url=r.submitted_url,
            original_filename=r.original_filename,
            published_at=r.published_at,
            captured_at=r.captured_at,
        )
        for r in rows
    ]
    digests = set(session.scalars(_SEARCHED_DIGESTS, params))
    indexed = session.scalar(_INDEXED_SOURCES, {"case_id": case_id}) or 0
    return Retrieval(excerpts=excerpts, indexed_sources=indexed, digests=digests)
