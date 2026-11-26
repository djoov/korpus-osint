"""Read access to sources and documents. Writes live in `ingest.py` and `upload.py`."""

import uuid
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, undefer

from app.cases.service import get_case
from app.core.errors import ApiError
from app.discovery.models import DiscoveryResult, DiscoverySearch
from app.jobs.models import IngestionJob
from app.rag.indexing import IndexProgress
from app.rag.models import Chunk, ChunkEmbedding
from app.sources.models import Document, IndexStatus, Source
from app.sources.schemas import (
    DocumentRead,
    DocumentText,
    FoundVia,
    IndexProgressRead,
    JobRead,
    SourceDetail,
    SourceStatusValue,
    SourceSummary,
    SourceTypeValue,
)
from app.storage.blobs import BlobStore


class SourceNotFound(ApiError):
    status_code = 404
    code = "source_not_found"
    message = "Source not found."


class DocumentNotFound(ApiError):
    status_code = 404
    code = "document_not_found"
    message = "Document not found."


def list_sources(
    session: Session,
    case_id: uuid.UUID,
    status: SourceStatusValue | Literal["all"],
    source_type: SourceTypeValue | Literal["all"],
    limit: int,
    offset: int,
    feed_id: uuid.UUID | None = None,
) -> tuple[list[SourceSummary], int]:
    get_case(session, case_id)  # 404 for unknown cases
    query = select(Source).where(Source.case_id == case_id)
    if feed_id is not None:
        query = query.where(Source.feed_id == feed_id)
    if status != "all":
        query = query.where(Source.status == status)
    if source_type != "all":
        query = query.where(Source.source_type == source_type)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    sources = session.scalars(
        query.order_by(Source.created_at.desc(), Source.id).limit(limit).offset(offset)
    ).all()

    ids = [s.id for s in sources]
    latest: dict[uuid.UUID, str] = {}
    counts: dict[uuid.UUID, int] = {}
    index: dict[uuid.UUID, set[str]] = {}
    if ids:
        for sid, index_status in session.execute(
            select(Document.source_id, Document.index_status).where(Document.source_id.in_(ids))
        ):
            index.setdefault(sid, set()).add(index_status)
        latest_rows = session.execute(
            select(Document.source_id, Document.parse_status)
            .where(Document.source_id.in_(ids))
            .ext(distinct_on(Document.source_id))
            .order_by(Document.source_id, Document.captured_at.desc())
        )
        latest = {sid: ps for sid, ps in latest_rows}
        count_rows = session.execute(
            select(Document.source_id, func.count())
            .where(Document.source_id.in_(ids))
            .group_by(Document.source_id)
        )
        counts = {sid: n for sid, n in count_rows}

    items = [
        SourceSummary(
            **_fields(s, SourceSummary),
            latest_parse_status=latest.get(s.id),  # type: ignore[arg-type]
            index_status=source_index_status(index.get(s.id, set())),  # type: ignore[arg-type]
            document_count=counts.get(s.id, 0),
        )
        for s in sources
    ]
    return items, total


def source_index_status(statuses: set[str]) -> str:
    """One index status for a source from those of its captures."""
    for status in (IndexStatus.INDEXED, IndexStatus.INDEXING, IndexStatus.FAILED):
        if status.value in statuses:
            return status.value
    return IndexStatus.NOT_INDEXED.value


def _fields(obj: object, schema: type[BaseModel]) -> dict[str, Any]:
    """Attributes of `obj` that `schema` declares and `obj` has (computed fields excluded)."""
    return {name: getattr(obj, name) for name in schema.model_fields if hasattr(obj, name)}


# Enough for every step of several captures and retries; the newest are kept.
MAX_JOBS_SHOWN = 50


def get_source_detail(
    session: Session,
    source_id: uuid.UUID,
    blobs: BlobStore,
    progress: IndexProgress | None = None,
) -> SourceDetail:
    source = session.get(Source, source_id)
    if source is None:
        raise SourceNotFound()
    documents = session.scalars(
        select(Document)
        .where(Document.source_id == source_id)
        .order_by(Document.captured_at.desc())
    ).all()
    jobs = session.scalars(
        select(IngestionJob)
        .where(IngestionJob.source_id == source_id)
        .order_by(IngestionJob.created_at.desc(), IngestionJob.id)
        .limit(MAX_JOBS_SHOWN)
    ).all()
    chunk_counts: dict[uuid.UUID, int] = {}
    methods: dict[uuid.UUID, tuple[str, str | None]] = {}
    if documents:
        ids = [d.id for d in documents]
        rows = session.execute(
            select(Chunk.document_id, func.count())
            .where(Chunk.document_id.in_(ids))
            .group_by(Chunk.document_id)
        )
        chunk_counts = {document_id: n for document_id, n in rows}
        # Chunker and embedding model, read from each capture's first chunk.
        firsts = session.execute(
            select(Chunk.document_id, Chunk.chunker, ChunkEmbedding.model)
            .outerjoin(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
            .where(Chunk.document_id.in_(ids), Chunk.ordinal == 0)
        )
        methods = {document_id: (chunker, model) for document_id, chunker, model in firsts}
    return SourceDetail(
        **_fields(source, SourceDetail),
        found_via=_found_via(session, source),
        documents=[
            _document_read(d, blobs, chunk_counts.get(d.id, 0), progress, methods.get(d.id))
            for d in documents
        ],
        latest_job=JobRead.model_validate(jobs[0]) if jobs else None,
        jobs=[JobRead.model_validate(j) for j in reversed(jobs)],
    )


def _found_via(session: Session, source: Source) -> FoundVia | None:
    if source.discovery_result_id is None:
        return None
    row = session.execute(
        select(DiscoveryResult, DiscoverySearch)
        .join(DiscoverySearch, DiscoverySearch.id == DiscoveryResult.search_id)
        .where(DiscoveryResult.id == source.discovery_result_id)
    ).first()
    if row is None:
        return None
    result, search = row
    return FoundVia(
        search_id=search.id,
        provider=search.provider,
        adapter=search.adapter,
        query=search.query,
        searched_at=search.created_at,
        rank=result.rank,
        external_id=result.external_id,
    )


def _document_read(
    document: Document,
    blobs: BlobStore,
    chunk_count: int,
    progress: IndexProgress | None,
    method: tuple[str, str | None] | None = None,
) -> DocumentRead:
    running = progress.get(document.id) if progress else None
    return DocumentRead(
        **_fields(document, DocumentRead),
        blob_available=blobs.exists(document.storage_key),
        chunk_count=chunk_count,
        chunker=method[0] if method else None,
        embedding_model=method[1] if method else None,
        index_progress=IndexProgressRead(done=running.done, total=running.total)
        if running
        else None,
    )


def get_document_text(session: Session, document_id: uuid.UUID) -> DocumentText:
    document = session.scalars(
        select(Document).where(Document.id == document_id).options(undefer(Document.extracted_text))
    ).first()
    if document is None:
        raise DocumentNotFound()
    return DocumentText(
        document_id=document.id,
        parse_status=document.parse_status,  # type: ignore[arg-type]
        char_count=len(document.extracted_text or ""),
        text=document.extracted_text,
    )
