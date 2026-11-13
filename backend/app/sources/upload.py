"""File uploads: PDF and plain text (FETCH_POLICY.md §5, DATA_MODEL.md §5.9).

The bytes are stored when the request arrives, so an upload is `captured` at once; text
extraction runs as a `parse_document` job. The file name is kept for display only and is
never used as a path or logged (it may contain personal data).
"""

import codecs
import itertools
import logging
import unicodedata
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cases.service import CaseArchived, get_case
from app.core.errors import ApiError
from app.db.base import utcnow
from app.ingestion.fetcher import PDF, TEXT
from app.jobs import queue
from app.jobs.models import JobKind
from app.sources.models import (
    Document,
    ParseStatus,
    RetrievalMethod,
    Source,
    SourceStatus,
    SourceType,
)
from app.storage.blobs import BlobStore

logger = logging.getLogger("korpus.ingest")

_CHUNK = 64 * 1024
_MAX_FILENAME = 255


class UnsupportedUpload(ApiError):
    status_code = 415
    code = "unsupported_content_type"
    message = "Only PDF files and plain-text (.txt) files can be uploaded."


class EmptyUpload(ApiError):
    status_code = 422
    code = "empty_file"
    message = "The file is empty."


@dataclass(frozen=True)
class UploadLimits:
    max_pdf_bytes: int
    max_text_bytes: int


def display_filename(raw: str | None) -> str | None:
    """The last path segment, without control characters, at most 255 characters."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = unicodedata.normalize("NFC", name)
    name = "".join(ch for ch in name if not unicodedata.category(ch).startswith("C"))
    return name.strip()[:_MAX_FILENAME] or None


def detect_type(head: bytes, filename: str | None, declared: str | None) -> str:
    """PDF by its signature; text only if declared or named as text and not binary.

    The declared type and the file name are hints; the bytes decide (FETCH_POLICY.md §5).
    """
    if head.startswith(b"%PDF-"):
        return PDF
    declared_type = (declared or "").split(";")[0].strip().lower()
    named_text = (filename or "").lower().endswith(".txt")
    if declared_type == TEXT or named_text:
        utf16 = head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        if utf16 or b"\x00" not in head:
            return TEXT
    raise UnsupportedUpload()


def _existing_upload(session: Session, case_id: uuid.UUID, sha256: str) -> Source | None:
    return session.scalars(
        select(Source)
        .join(Document, Document.source_id == Source.id)
        .where(
            Source.case_id == case_id,
            Source.source_type == SourceType.UPLOAD.value,
            Document.content_sha256 == sha256,
        )
        .order_by(Source.created_at)
        .limit(1)
    ).first()


def submit_upload(
    session: Session,
    blobs: BlobStore,
    case_id: uuid.UUID,
    file: BinaryIO,
    filename: str | None,
    declared_type: str | None,
    limits: UploadLimits,
) -> tuple[Source, bool]:
    """Store the file and queue parsing. Returns (source, duplicate).

    The same bytes uploaded again to the same case return the existing source.
    """
    case = get_case(session, case_id)
    if case.is_archived:
        raise CaseArchived()

    head = file.read(_CHUNK)
    if not head:
        raise EmptyUpload()
    try:
        content_type = detect_type(head, filename, declared_type)
    except UnsupportedUpload:
        logger.info("upload rejected", extra={"case_id": str(case_id), "reason": "content_type"})
        raise
    max_bytes = limits.max_pdf_bytes if content_type == PDF else limits.max_text_bytes
    rest: Iterator[bytes] = iter(lambda: file.read(_CHUNK), b"")
    stored = blobs.put(itertools.chain([head], rest), max_bytes=max_bytes)

    # Serialize uploads of the same bytes into the same case, so two identical uploads
    # sent at once still produce one source. The lock ends with the transaction.
    session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"{case_id}:{stored.sha256}", 0)))
    )
    existing = _existing_upload(session, case_id, stored.sha256)
    if existing is not None:
        session.commit()
        logger.info("upload dedup hit", extra={"source_id": str(existing.id)})
        return existing, True

    now = utcnow()
    source = Source(
        case_id=case_id,
        source_type=SourceType.UPLOAD.value,
        retrieval_method=RetrievalMethod.UPLOAD.value,
        original_filename=display_filename(filename),
        status=SourceStatus.CAPTURED.value,
        first_collected_at=now,
        last_attempt_at=now,
        created_at=now,
        updated_at=now,
    )
    session.add(source)
    session.flush()
    document = Document(
        source_id=source.id,
        case_id=case_id,
        captured_at=now,
        content_type=content_type,
        byte_size=stored.size,
        content_sha256=stored.sha256,
        storage_key=stored.key,
        parse_status=ParseStatus.PENDING.value,
    )
    session.add(document)
    session.flush()
    queue.enqueue(
        session,
        JobKind.PARSE_DOCUMENT,
        case_id=case_id,
        source_id=source.id,
        document_id=document.id,
    )
    session.commit()
    logger.info(
        "upload stored",
        extra={
            "source_id": str(source.id),
            "case_id": str(case_id),
            "content_type": content_type,
            "bytes": stored.size,
            "sha256": stored.sha256,
        },
    )
    return source, False
