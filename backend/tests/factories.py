"""Test-only helpers that insert records directly. Ingestion endpoints arrive in 2B–2D."""

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.cases.models import InvestigationCase
from app.sources.models import Document, Source
from app.storage.blobs import LocalBlobStore, key_for


def make_case(session: Session, **fields: Any) -> InvestigationCase:
    case = InvestigationCase(title=fields.pop("title", "Test case"), **fields)
    session.add(case)
    session.commit()
    return case


def make_source(session: Session, case_id: uuid.UUID, **fields: Any) -> Source:
    defaults: dict[str, Any] = {
        "source_type": "web_page",
        "retrieval_method": "manual_url",
        "submitted_url": f"https://example.org/{uuid.uuid4().hex[:8]}",
        "status": "pending",
    }
    defaults["canonical_url"] = fields.get("submitted_url", defaults["submitted_url"])
    source = Source(case_id=case_id, **(defaults | fields))
    session.add(source)
    session.commit()
    return source


def make_document(
    session: Session,
    source: Source,
    *,
    body: bytes = b"<html>hello</html>",
    blobs: LocalBlobStore | None = None,
    **fields: Any,
) -> Document:
    """Creates a document. With `blobs`, the bytes are really stored."""
    if blobs is not None:
        stored = blobs.put_bytes(body, max_bytes=10_000_000)
        sha, key = stored.sha256, stored.key
    else:
        sha = hashlib.sha256(body).hexdigest()
        key = key_for(sha)
    defaults: dict[str, Any] = {
        "captured_at": datetime.now(UTC),
        "content_type": "text/html",
        "byte_size": len(body),
        "content_sha256": sha,
        "storage_key": key,
    }
    document = Document(source_id=source.id, case_id=source.case_id, **(defaults | fields))
    session.add(document)
    session.commit()
    return document
