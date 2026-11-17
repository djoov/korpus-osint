"""Endpoints for sources and documents."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.api.errors import ERROR_RESPONSES, ErrorBody
from app.core.config import Settings
from app.core.errors import ApiError
from app.db.session import get_session
from app.sources import ingest, service, upload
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
    feed_id: Annotated[
        uuid.UUID | None, Query(description="Only sources collected from this feed.")
    ] = None,
) -> SourceList:
    items, total = service.list_sources(
        session, case_id, status, source_type, limit, offset, feed_id
    )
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


# Room for the multipart envelope (boundaries, part headers) around the file itself.
_MULTIPART_OVERHEAD = 64 * 1024


class LengthRequired(ApiError):
    status_code = 411
    code = "length_required"
    message = "Uploads need a Content-Length header."


class UploadTooLarge(ApiError):
    status_code = 413
    code = "too_large"
    message = "The file exceeds the upload size limit."


class FileRequired(ApiError):
    status_code = 422
    code = "file_required"
    message = "Send one file in a multipart/form-data field named 'file'."


_UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


@router.post(
    "/cases/{case_id}/uploads",
    response_model=SourceSubmission,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": SourceSubmission, "description": "The same file was already in the case."},
        411: {"model": ErrorBody},
        413: {"model": ErrorBody},
        415: {"model": ErrorBody},
    },
    openapi_extra=_UPLOAD_BODY,
)
async def upload_file(
    case_id: uuid.UUID, request: Request, response: Response, session: SessionDep, blobs: BlobsDep
) -> SourceSubmission:
    """Upload one PDF or plain-text file (201), or return the existing upload of the same
    bytes (200). Text extraction runs in the background."""
    settings: Settings = request.app.state.settings
    limits = upload.UploadLimits(
        max_pdf_bytes=settings.upload_max_pdf_bytes,
        max_text_bytes=settings.upload_max_text_bytes,
    )
    # Refuse oversized bodies before reading them; the exact limit per type is enforced
    # again while the file is stored.
    length = request.headers.get("content-length", "")
    if not length.isdigit():
        raise LengthRequired()
    max_body = max(limits.max_pdf_bytes, limits.max_text_bytes) + _MULTIPART_OVERHEAD
    if int(length) > max_body:
        raise UploadTooLarge(details={"max_bytes": max_body - _MULTIPART_OVERHEAD})

    form = await request.form(max_files=1, max_fields=1)
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise FileRequired()
        source, duplicate = await run_in_threadpool(
            upload.submit_upload,
            session,
            blobs,
            case_id,
            file.file,
            file.filename,
            file.content_type,
            limits,
        )
    finally:
        await form.close()
    if duplicate:
        response.status_code = status.HTTP_200_OK
    detail = await run_in_threadpool(service.get_source_detail, session, source.id, blobs)
    return SourceSubmission(source=detail, duplicate=duplicate)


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
def get_source(
    source_id: uuid.UUID, request: Request, session: SessionDep, blobs: BlobsDep
) -> SourceDetail:
    return service.get_source_detail(session, source_id, blobs, request.app.state.index_progress)


@router.get("/documents/{document_id}/text", response_model=DocumentText)
def get_document_text(document_id: uuid.UUID, session: SessionDep) -> DocumentText:
    return service.get_document_text(session, document_id)
