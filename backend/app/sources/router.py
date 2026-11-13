"""Endpoints for sources and documents."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.errors import ERROR_RESPONSES
from app.db.session import get_session
from app.sources import ingest, service
from app.sources.schemas import (
    DocumentText,
    SourceDetail,
    SourceList,
    SourceStatusValue,
    SourceSubmission,
    SourceTypeValue,
    SourceUrlIn,
)
from app.storage.blobs import BlobStore

router = APIRouter(tags=["sources"], responses=ERROR_RESPONSES)

SessionDep = Annotated[Session, Depends(get_session)]


def get_blob_store(request: Request) -> BlobStore:
    return request.app.state.blob_store


BlobsDep = Annotated[BlobStore, Depends(get_blob_store)]


@router.get("/cases/{case_id}/sources", response_model=SourceList)
def list_sources(
    case_id: uuid.UUID,
    session: SessionDep,
    status: SourceStatusValue | Literal["all"] = "all",
    source_type: SourceTypeValue | Literal["all"] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SourceList:
    items, total = service.list_sources(session, case_id, status, source_type, limit, offset)
    return SourceList(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/cases/{case_id}/sources",
    response_model=SourceSubmission,
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"model": SourceSubmission, "description": "The URL was already in the case."}},
)
def submit_url(
    case_id: uuid.UUID, data: SourceUrlIn, response: Response, session: SessionDep, blobs: BlobsDep
) -> SourceSubmission:
    """Queue a public URL for fetching (202), or return the existing source (200)."""
    source, duplicate = ingest.submit_url(session, case_id, data.url)
    if duplicate:
        response.status_code = status.HTTP_200_OK
    return SourceSubmission(
        source=service.get_source_detail(session, source.id, blobs), duplicate=duplicate
    )


@router.post("/sources/{source_id}/retry", response_model=SourceDetail, status_code=202)
def retry_source(source_id: uuid.UUID, session: SessionDep, blobs: BlobsDep) -> SourceDetail:
    """Queue a new attempt for a failed source."""
    ingest.retry_source(session, source_id)
    return service.get_source_detail(session, source_id, blobs)


@router.post("/sources/{source_id}/refetch", response_model=SourceDetail, status_code=202)
def refetch_source(source_id: uuid.UUID, session: SessionDep, blobs: BlobsDep) -> SourceDetail:
    """Queue a new capture of a captured source; earlier captures are kept."""
    ingest.refetch_source(session, source_id)
    return service.get_source_detail(session, source_id, blobs)


@router.get("/sources/{source_id}", response_model=SourceDetail)
def get_source(source_id: uuid.UUID, session: SessionDep, blobs: BlobsDep) -> SourceDetail:
    return service.get_source_detail(session, source_id, blobs)


@router.get("/documents/{document_id}/text", response_model=DocumentText)
def get_document_text(document_id: uuid.UUID, session: SessionDep) -> DocumentText:
    return service.get_document_text(session, document_id)
