"""Indexing a document: chunk its text, embed every chunk, store both (RAG_DESIGN.md §5).

- Queued automatically when text extraction succeeds (`enqueue_indexing`), and by the
  backfill migration for documents extracted before Phase 3.
- Same-text rule: a capture whose text equals a capture of the same source that is
  already indexed is not indexed again (`index_error = "same_text: ..."`).
- All or nothing: chunks and embeddings are computed first and written in the job's own
  transaction, which the worker commits together with the job's success. A failed or
  interrupted job leaves no partial index; re-indexing replaces the document's chunks.
- A chunk over `MAX_TOKENS` (exact count from the embedding response) is split in two
  and embedded again, repeatedly, until every piece fits.
- Long jobs extend their lease while they work (ADR-0006). Progress is kept in process
  memory for the API (the worker runs in the API process).
- Logs carry ids, counts, durations, and the model; never chunk text.
"""

import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, undefer

from app.db.base import utcnow
from app.jobs import queue
from app.jobs.models import IngestionJob, JobKind, JobStatus
from app.jobs.queue import ClaimedJob, JobError
from app.rag.chunker import CHUNKER_NAME, TextChunk, chunk_text, split_in_two
from app.rag.embeddings import Embedding, EmbeddingProvider, ModelError
from app.rag.gate import ModelGate
from app.rag.models import Chunk, ChunkEmbedding, embedding_column_dimension
from app.sources.models import Document, IndexStatus, ParseStatus

logger = logging.getLogger("korpus.index")

MAX_TOKENS = 512
LEASE_EVERY_S = 60.0
# While an answer is generated, indexing waits in steps of this length, keeping its lease.
GATE_WAIT_S = 30.0
SAME_TEXT = "same_text"
ACTIVE = (JobStatus.QUEUED.value, JobStatus.RUNNING.value)


@dataclass(frozen=True)
class Progress:
    done: int
    total: int  # grows when an over-long chunk is split


class IndexProgress:
    """Progress of running index jobs, shared between worker threads and API requests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: dict[uuid.UUID, Progress] = {}

    def set(self, document_id: uuid.UUID, done: int, total: int) -> None:
        with self._lock:
            self._running[document_id] = Progress(done, total)

    def clear(self, document_id: uuid.UUID) -> None:
        with self._lock:
            self._running.pop(document_id, None)

    def get(self, document_id: uuid.UUID) -> Progress | None:
        with self._lock:
            return self._running.get(document_id)


def active_index_job(session: Session, document_id: uuid.UUID) -> uuid.UUID | None:
    return session.scalar(
        select(IngestionJob.id).where(
            IngestionJob.document_id == document_id,
            IngestionJob.kind == JobKind.INDEX_DOCUMENT.value,
            IngestionJob.status.in_(ACTIVE),
        )
    )


def enqueue_indexing(session: Session, document: Document) -> bool:
    """Queue indexing of a document with extracted text, unless it is already queued or
    running. Marks it `indexing`. The caller commits. Returns whether a job was added."""
    if active_index_job(session, document.id) is not None:
        return False
    queue.enqueue(
        session,
        JobKind.INDEX_DOCUMENT,
        case_id=document.case_id,
        source_id=document.source_id,
        document_id=document.id,
    )
    document.index_status = IndexStatus.INDEXING.value
    document.index_error = None
    document.updated_at = utcnow()
    return True


def _error_text(code: str, detail: str) -> str:
    return f"{code}: {detail}" if detail else code


class IndexDocumentHandler:
    def __init__(
        self,
        provider: EmbeddingProvider,
        progress: IndexProgress,
        *,
        max_tokens: int = MAX_TOKENS,
        clock: Callable[[], float] = time.monotonic,
        gate: ModelGate | None = None,
    ) -> None:
        self._provider = provider
        self._progress = progress
        self._max_tokens = max_tokens
        self._clock = clock
        self._gate = gate

    def run(self, session: Session, job: ClaimedJob) -> None:
        document = session.scalars(
            select(Document)
            .where(Document.id == job.document_id)
            .options(undefer(Document.extracted_text))
        ).first()
        if document is None:
            raise JobError("document_missing", "The document no longer exists.")
        text = document.extracted_text
        if document.parse_status != ParseStatus.PARSED.value or not text or not text.strip():
            raise JobError("text_missing", "The document has no extracted text to index.")
        log = {"document_id": str(document.id), "source_id": str(document.source_id)}

        earlier = session.scalar(
            select(Document.id).where(
                Document.source_id == document.source_id,
                Document.id != document.id,
                Document.text_sha256 == document.text_sha256,
                Document.index_status == IndexStatus.INDEXED.value,
            )
        )
        if earlier is not None:
            session.execute(delete(Chunk).where(Chunk.document_id == document.id))
            document.index_status = IndexStatus.NOT_INDEXED.value
            document.index_error = _error_text(SAME_TEXT, str(earlier))
            document.updated_at = utcnow()
            logger.info("index skipped: same text as an indexed capture", extra=log)
            return

        column = embedding_column_dimension(session)
        if column != self._provider.dimension:
            raise JobError(
                "dimension_mismatch",
                f"KORPUS_EMBEDDING_DIMENSION is {self._provider.dimension}; the database "
                f"column holds {column}.",
            )
        try:
            model = self._provider.describe()
        except ModelError as error:
            raise JobError(error.code, error.detail, transient=error.transient) from error
        if model.supports_embedding is False:
            raise JobError("model_not_embedding", f"Model {model.name!r} cannot embed text.")

        paged = document.content_type == "application/pdf"
        chunks = chunk_text(text, paged=paged)
        session.commit()  # no transaction stays open while the model works
        started = self._clock()
        try:
            results = self._embed_all(session, job, document.id, text, chunks)
        finally:
            self._progress.clear(document.id)

        session.execute(delete(Chunk).where(Chunk.document_id == document.id))
        for ordinal, (piece, embedding) in enumerate(results):
            chunk = Chunk(
                document_id=document.id,
                case_id=document.case_id,
                ordinal=ordinal,
                text=piece.text,
                char_start=piece.char_start,
                char_end=piece.char_end,
                page_start=piece.page,
                page_end=piece.page,
                token_count=embedding.token_count,
                chunker=CHUNKER_NAME,
            )
            session.add(chunk)
            session.flush()
            session.add(
                ChunkEmbedding(
                    chunk_id=chunk.id,
                    model=self._provider.model,
                    model_digest=model.digest,
                    dimension=len(embedding.vector),
                    embedding=embedding.vector,
                )
            )
        document.index_status = IndexStatus.INDEXED.value
        document.index_error = None
        document.updated_at = utcnow()
        logger.info(
            "document indexed",
            extra=log
            | {
                "chunks": len(results),
                "split": len(results) - len(chunks),
                "tokens": sum(e.token_count for _, e in results),
                "duration_ms": round((self._clock() - started) * 1000),
                "model": self._provider.model,
                "model_digest": model.digest,
            },
        )

    def _embed_all(
        self,
        session: Session,
        job: ClaimedJob,
        document_id: uuid.UUID,
        text: str,
        chunks: list[TextChunk],
    ) -> list[tuple[TextChunk, Embedding]]:
        pending = deque(chunks)
        total = len(chunks)
        results: list[tuple[TextChunk, Embedding]] = []
        lease_at = self._clock()
        self._progress.set(document_id, 0, total)
        while pending:
            piece = pending.popleft()
            if self._gate is not None:
                # An answer is being generated: let it have the GPU (RAG_DESIGN.md §11).
                while not self._gate.wait_until_idle(GATE_WAIT_S):
                    lease_at = self._keep_lease(session, job, lease_at, force=True)
            embedding: Embedding | None
            try:
                embedding = self._provider.embed(piece.text)
            except ModelError as error:
                if error.code != "input_too_long":
                    raise JobError(error.code, error.detail, transient=error.transient) from error
                embedding = None
            if embedding is None or embedding.token_count > self._max_tokens:
                try:
                    first, second = split_in_two(text, piece)
                except ValueError as exc:
                    raise JobError(
                        "chunk_too_long", "A piece of text cannot be split small enough."
                    ) from exc
                pending.appendleft(second)
                pending.appendleft(first)
                total += 1
                continue
            results.append((piece, embedding))
            self._progress.set(document_id, len(results), total)
            lease_at = self._keep_lease(session, job, lease_at)
        return results

    def _keep_lease(
        self, session: Session, job: ClaimedJob, lease_at: float, *, force: bool = False
    ) -> float:
        """Extend the job's lease when a minute has passed (or when forced)."""
        if not force and self._clock() - lease_at < LEASE_EVERY_S:
            return lease_at
        if not queue.extend_lease(session, job):
            raise JobError("lease_lost", "Another worker took over this job.")
        return self._clock()

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None:
        if job.document_id is not None:
            self._progress.clear(job.document_id)
        document = session.get(Document, job.document_id)
        if document is None:
            return
        # While a retry is queued the document stays "indexing"; the error says why.
        document.index_status = (IndexStatus.INDEXING if will_retry else IndexStatus.FAILED).value
        document.index_error = _error_text(error.code, error.detail)
        document.updated_at = utcnow()
