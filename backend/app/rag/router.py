"""Endpoints for a document's index: its chunks, and queueing indexing again (RAG_DESIGN.md §6)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import ERROR_RESPONSES
from app.cases.service import get_case
from app.core.errors import ApiError
from app.db.session import get_session
from app.rag.indexing import active_index_job, enqueue_indexing
from app.rag.models import Chunk, ChunkEmbedding
from app.sources import service as sources
from app.sources.models import Document, IndexStatus, ParseStatus
from app.sources.schemas import SourceDetail

router = APIRouter(tags=["index"], responses=ERROR_RESPONSES)

SessionDep = Annotated[Session, Depends(get_session)]


class IndexInProgress(ApiError):
    status_code = 409
    code = "index_in_progress"
    message = "This capture is already queued for indexing or being indexed."


class TextMissing(ApiError):
    status_code = 409
    code = "text_missing"
    message = "This capture has no extracted text to index."


class ChunkRead(BaseModel):
    id: uuid.UUID
    ordinal: int
    text: str
    char_start: int
    char_end: int
    page_start: int | None
    page_end: int | None
    token_count: int


class ChunkList(BaseModel):
    document_id: uuid.UUID
    items: list[ChunkRead]
    total: int
    limit: int
    offset: int
    chunker: str | None
    model: str | None
    model_digest: str | None


class RetryResult(BaseModel):
    queued: int


def _document(session: Session, document_id: uuid.UUID) -> Document:
    document = session.get(Document, document_id, with_for_update=True)
    if document is None:
        raise sources.DocumentNotFound()
    return document


@router.get("/documents/{document_id}/chunks", response_model=ChunkList)
def list_chunks(
    document_id: uuid.UUID,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ChunkList:
    """The chunks retrieval will see for one capture, in order, as verbatim text."""
    if session.get(Document, document_id) is None:
        raise sources.DocumentNotFound()
    where = Chunk.document_id == document_id
    total = session.scalar(select(func.count()).select_from(Chunk).where(where)) or 0
    chunks = session.scalars(
        select(Chunk).where(where).order_by(Chunk.ordinal).limit(limit).offset(offset)
    ).all()
    first = session.execute(
        select(Chunk.chunker, ChunkEmbedding.model, ChunkEmbedding.model_digest)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
        .where(where)
        .limit(1)
    ).first()
    return ChunkList(
        document_id=document_id,
        items=[ChunkRead.model_validate(c, from_attributes=True) for c in chunks],
        total=total,
        limit=limit,
        offset=offset,
        chunker=first.chunker if first else None,
        model=first.model if first else None,
        model_digest=first.model_digest if first else None,
    )


@router.post("/documents/{document_id}/index", response_model=SourceDetail, status_code=202)
def index_document(document_id: uuid.UUID, request: Request, session: SessionDep) -> SourceDetail:
    """Queue indexing of one capture again (after a failure, or to rebuild its chunks)."""
    document = _document(session, document_id)
    if document.parse_status != ParseStatus.PARSED.value:
        raise TextMissing()
    if active_index_job(session, document.id) is not None:
        raise IndexInProgress()
    enqueue_indexing(session, document)
    session.commit()
    return sources.get_source_detail(
        session, document.source_id, request.app.state.blob_store, request.app.state.index_progress
    )


@router.post("/cases/{case_id}/index/retry-failed", response_model=RetryResult, status_code=202)
def retry_failed(case_id: uuid.UUID, session: SessionDep) -> RetryResult:
    """Queue indexing again for every capture in the case whose indexing failed."""
    get_case(session, case_id)
    failed = session.scalars(
        select(Document)
        .where(
            Document.case_id == case_id,
            Document.index_status == IndexStatus.FAILED.value,
            Document.parse_status == ParseStatus.PARSED.value,
        )
        .with_for_update()
    ).all()
    queued = sum(enqueue_indexing(session, d) for d in failed)
    session.commit()
    return RetryResult(queued=queued)
