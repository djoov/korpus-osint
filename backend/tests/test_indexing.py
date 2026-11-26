"""Indexing documents (RAG_DESIGN.md §5-6) against the real test database, with a fake
embedding provider."""

import hashlib
import math
import threading
import uuid
from collections.abc import Callable
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import queue
from app.jobs.models import IngestionJob, JobKind
from app.jobs.worker import Worker
from app.rag.chunker import CHUNKER_NAME, MAX_CHARS
from app.rag.embeddings import Embedding, ModelError, ModelInfo
from app.rag.indexing import IndexDocumentHandler, IndexProgress, enqueue_indexing
from app.rag.models import EMBEDDING_DIMENSION, Chunk, ChunkEmbedding
from app.sources.models import Document, Source
from tests.conftest import run_migrations
from tests.factories import make_case, make_document, make_source

DIGEST = "d" * 64
PARAGRAPH = (
    "Dana penanggulangan banjir tahun 2025 menjadi sorotan setelah laporan audit menemukan "
    "selisih antara anggaran yang disetujui dan realisasi di lapangan. "
)
LONG_TEXT = "\n\n".join(PARAGRAPH * 5 for _ in range(8))  # about 6,800 characters


class FakeProvider:
    """Deterministic unit vectors; one token per four characters unless told otherwise."""

    def __init__(
        self,
        *,
        dimension: int = EMBEDDING_DIMENSION,
        tokens: Callable[[str], int] = lambda t: max(1, len(t) // 4),
        fail_at: int | None = None,
        error: ModelError | None = None,
        too_long_over: int | None = None,
    ) -> None:
        self.model = "bge-m3"
        self.dimension = dimension
        self._tokens = tokens
        self._fail_at = fail_at
        self._error = error
        self._too_long_over = too_long_over
        self.calls: list[str] = []

    def describe(self) -> ModelInfo:
        return ModelInfo("bge-m3:latest", DIGEST, self.dimension, 8192, True)

    def embed(self, text: str) -> Embedding:
        self.calls.append(text)
        if self._fail_at is not None and len(self.calls) >= self._fail_at:
            assert self._error is not None
            raise self._error
        if self._too_long_over is not None and len(text) > self._too_long_over:
            raise ModelError("input_too_long", "the input length exceeds the context length")
        seed = int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)
        vector = [0.0] * self.dimension
        vector[seed % self.dimension] = 1.0
        return Embedding(vector=vector, token_count=self._tokens(text))


def parsed_document(
    session: Session, body: str = LONG_TEXT, *, source=None, **fields: object
) -> Document:
    if source is None:
        case = make_case(session)
        source = make_source(session, case.id, status="captured")
    document = make_document(
        session,
        source,
        body=uuid.uuid4().bytes,  # distinct original bytes per capture
        **(
            {
                "parse_status": "parsed",
                "extracted_text": body,
                "text_sha256": hashlib.sha256(body.encode()).hexdigest(),
            }
            | fields
        ),
    )
    return document


def legacy_source(session: Session) -> SimpleNamespace:
    """A source inserted with only the columns of an older schema (migration tests run
    against downgraded databases, where the ORM model has columns the table lacks)."""
    case = make_case(session)
    source_id = uuid.uuid4()
    url = f"https://example.org/{source_id.hex[:8]}"
    session.execute(
        text(
            "INSERT INTO source (id, case_id, source_type, retrieval_method, submitted_url,"
            " canonical_url, status, created_at, updated_at) VALUES (:id, :case_id,"
            " 'web_page', 'manual_url', :url, :url, 'captured', now(), now())"
        ),
        {"id": source_id, "case_id": case.id, "url": url},
    )
    session.commit()
    return SimpleNamespace(id=source_id, case_id=case.id)


def queue_index(session: Session, document: Document) -> None:
    assert enqueue_indexing(session, document)
    session.commit()


def worker(
    factory: sessionmaker[Session], provider: FakeProvider, progress: IndexProgress | None = None
) -> Worker:
    handler = IndexDocumentHandler(provider, progress or IndexProgress())
    return Worker(factory, {"index_document": handler}, threads=0)


def fresh(session: Session, document: Document) -> Document:
    session.expire_all()
    found = session.get(Document, document.id)
    assert found is not None
    return found


def chunks_of(session: Session, document: Document) -> list[Chunk]:
    return list(
        session.scalars(
            select(Chunk).where(Chunk.document_id == document.id).order_by(Chunk.ordinal)
        )
    )


# --- the job ------------------------------------------------------------------------


def test_indexes_verbatim_chunks_with_embeddings(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)
    assert fresh(db_session, document).index_status == "indexing"
    provider = FakeProvider()
    progress = IndexProgress()

    assert worker(session_factory, provider, progress).run_once()

    document = fresh(db_session, document)
    assert (document.index_status, document.index_error) == ("indexed", None)
    chunks = chunks_of(db_session, document)
    assert len(chunks) == len(provider.calls) > 1
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert chunk.text == LONG_TEXT[chunk.char_start : chunk.char_end]
        assert (chunk.case_id, chunk.chunker) == (document.case_id, CHUNKER_NAME)
        assert (chunk.page_start, chunk.page_end) == (None, None)
        assert chunk.token_count == max(1, len(chunk.text) // 4)
    embeddings = db_session.scalars(select(ChunkEmbedding)).all()
    assert len(embeddings) == len(chunks)
    assert {(e.model, e.model_digest, e.dimension) for e in embeddings} == {
        ("bge-m3", DIGEST, EMBEDDING_DIMENSION)
    }
    assert progress.get(document.id) is None
    job = db_session.scalars(select(IngestionJob)).one()
    assert job.status == "succeeded"


def test_pdf_chunks_carry_their_page(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    body = "Halaman satu berisi ringkasan.\fHalaman dua berisi temuan."
    document = parsed_document(db_session, body, content_type="application/pdf", page_count=2)
    queue_index(db_session, document)

    worker(session_factory, FakeProvider()).run_once()

    chunks = chunks_of(db_session, document)
    assert [(c.text, c.page_start, c.page_end) for c in chunks] == [
        ("Halaman satu berisi ringkasan.", 1, 1),
        ("Halaman dua berisi temuan.", 2, 2),
    ]


def test_chunks_over_the_token_limit_are_split_until_they_fit(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)
    # One token per character: every chunk over 512 characters must be split.
    provider = FakeProvider(tokens=len)

    worker(session_factory, provider).run_once()

    document = fresh(db_session, document)
    assert document.index_status == "indexed"
    chunks = chunks_of(db_session, document)
    assert all(c.token_count <= 512 for c in chunks)
    assert all(c.text == LONG_TEXT[c.char_start : c.char_end] for c in chunks)
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert len(provider.calls) > len(chunks)  # the over-long ones were tried first
    covered = "".join(LONG_TEXT[c.char_start : c.char_end] for c in chunks)
    assert len(covered) >= len(LONG_TEXT.replace("\n\n", ""))  # nothing lost


def test_input_over_the_model_context_is_split_too(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)

    worker(session_factory, FakeProvider(too_long_over=MAX_CHARS // 4)).run_once()

    chunks = chunks_of(db_session, document)
    assert fresh(db_session, document).index_status == "indexed"
    assert chunks and all(len(c.text) <= MAX_CHARS // 4 for c in chunks)


def test_a_capture_with_the_same_text_as_an_indexed_one_is_skipped(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    first = parsed_document(db_session)
    queue_index(db_session, first)
    worker(session_factory, FakeProvider()).run_once()
    second = parsed_document(db_session, source=db_session.get(Source, first.source_id))
    queue_index(db_session, second)
    provider = FakeProvider()

    worker(session_factory, provider).run_once()

    second = fresh(db_session, second)
    assert second.index_status == "not_indexed"
    assert second.index_error == f"same_text: {first.id}"
    assert chunks_of(db_session, second) == []
    assert provider.calls == []


def test_a_failure_writes_nothing_and_a_transient_one_is_retried(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)
    error = ModelError("ollama_unavailable", "Ollama is not reachable.", transient=True)

    worker(session_factory, FakeProvider(fail_at=3, error=error)).run_once()

    document = fresh(db_session, document)
    assert chunks_of(db_session, document) == []  # all or nothing
    assert document.index_status == "indexing"  # a retry is queued
    assert document.index_error == "ollama_unavailable: Ollama is not reachable."
    job = db_session.scalars(select(IngestionJob)).one()
    assert (job.status, job.error_code) == ("queued", "ollama_unavailable")


def test_a_permanent_failure_marks_the_document_failed(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)
    error = ModelError("model_missing", "Run: ollama pull bge-m3")

    worker(session_factory, FakeProvider(fail_at=1, error=error)).run_once()

    document = fresh(db_session, document)
    assert document.index_status == "failed"
    assert document.index_error == "model_missing: Run: ollama pull bge-m3"
    assert db_session.scalars(select(IngestionJob.status)).one() == "failed"


def test_reindexing_replaces_the_chunks(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)
    worker(session_factory, FakeProvider()).run_once()
    first_ids = {c.id for c in chunks_of(db_session, document)}

    queue_index(db_session, fresh(db_session, document))
    worker(session_factory, FakeProvider()).run_once()

    second = chunks_of(db_session, document)
    assert second and not first_ids & {c.id for c in second}
    assert db_session.scalar(select(func.count()).select_from(ChunkEmbedding)) == len(second)


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        ({"provider": FakeProvider(dimension=768)}, "dimension_mismatch"),
        ({"parse_status": "empty", "body": ""}, "text_missing"),
    ],
)
def test_configuration_and_input_problems_fail_permanently(
    db_session: Session, session_factory: sessionmaker[Session], setup: dict, code: str
) -> None:
    fields = {k: v for k, v in setup.items() if k == "parse_status"}
    document = parsed_document(db_session, setup.get("body", LONG_TEXT))
    for key, value in fields.items():
        setattr(document, key, value)
    db_session.commit()
    queue.enqueue(
        db_session,
        JobKind.INDEX_DOCUMENT,
        case_id=document.case_id,
        source_id=document.source_id,
        document_id=document.id,
    )
    db_session.commit()

    worker(session_factory, setup.get("provider", FakeProvider())).run_once()

    document = fresh(db_session, document)
    assert document.index_status == "failed"
    assert document.index_error is not None and document.index_error.startswith(code)


def test_long_jobs_extend_their_lease(
    db_session: Session, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)
    ticks = iter(range(0, 10_000, 61))
    extended: list[uuid.UUID] = []
    real_extend = queue.extend_lease

    def spy(session: Session, job: queue.ClaimedJob, *args: object) -> bool:
        extended.append(job.id)
        return real_extend(session, job)

    monkeypatch.setattr(queue, "extend_lease", spy)
    handler = IndexDocumentHandler(FakeProvider(), IndexProgress(), clock=lambda: next(ticks))
    Worker(session_factory, {"index_document": handler}, threads=0).run_once()

    assert len(extended) >= 2
    assert fresh(db_session, document).index_status == "indexed"


def test_a_lost_lease_stops_the_job_without_writing(
    db_session: Session, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)
    ticks = iter(range(0, 10_000, 61))
    monkeypatch.setattr(queue, "extend_lease", lambda *_args: False)
    handler = IndexDocumentHandler(FakeProvider(), IndexProgress(), clock=lambda: next(ticks))

    Worker(session_factory, {"index_document": handler}, threads=0).run_once()

    assert chunks_of(db_session, document) == []


# --- queueing -----------------------------------------------------------------------


def test_indexing_is_queued_once(db_session: Session) -> None:
    document = parsed_document(db_session)
    assert enqueue_indexing(db_session, document) is True
    assert enqueue_indexing(db_session, document) is False
    db_session.commit()
    assert db_session.scalar(select(func.count()).select_from(IngestionJob)) == 1


def test_only_one_index_job_runs_at_a_time(db_session: Session) -> None:
    first = parsed_document(db_session)
    second = parsed_document(db_session)
    queue_index(db_session, first)
    queue_index(db_session, second)
    queue.enqueue(
        db_session, JobKind.FETCH_SOURCE, case_id=first.case_id, source_id=first.source_id
    )
    db_session.commit()
    db_session.execute(
        update(IngestionJob).values(next_attempt_at=func.now() - timedelta(seconds=1))
    )
    db_session.commit()

    claimed = [queue.claim(db_session) for _ in range(3)]

    kinds = [c.kind if c else None for c in claimed]
    assert kinds.count("index_document") == 1
    assert "fetch_source" in kinds
    assert kinds[-1] is None  # the second index job waits

    # An expired lease frees the slot.
    db_session.execute(
        update(IngestionJob)
        .where(IngestionJob.status == "running", IngestionJob.kind == "index_document")
        .values(locked_until=func.now() - timedelta(seconds=1))
    )
    db_session.commit()
    assert queue.claim(db_session) is not None


# --- API ----------------------------------------------------------------------------


def index_with_api(db_client: TestClient, provider: FakeProvider | None = None) -> int:
    app = db_client.app
    handler = IndexDocumentHandler(provider or FakeProvider(), app.state.index_progress)  # type: ignore[attr-defined]
    w = Worker(app.state.session_factory, {"index_document": handler}, threads=0)  # type: ignore[attr-defined]
    n = 0
    while w.run_once():
        n += 1
    return n


def test_api_shows_index_state_chunks_and_retries(
    db_client: TestClient, db_session: Session
) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)

    source = db_client.get(f"/api/sources/{document.source_id}").json()
    [doc] = source["documents"]
    assert (doc["index_status"], doc["chunk_count"], doc["index_progress"]) == ("indexing", 0, None)
    listed = db_client.get(f"/api/cases/{document.case_id}/sources").json()["items"][0]
    assert listed["index_status"] == "indexing"
    busy = db_client.post(f"/api/documents/{document.id}/index")
    assert (busy.status_code, busy.json()["error"]["code"]) == (409, "index_in_progress")

    index_with_api(db_client)

    detail = db_client.get(f"/api/sources/{document.source_id}").json()
    [doc] = detail["documents"]
    assert doc["index_status"] == "indexed" and doc["chunk_count"] > 1
    assert (doc["chunker"], doc["embedding_model"]) == (CHUNKER_NAME, "bge-m3")
    # Every job of the source, oldest first, with the capture it worked on and its times.
    index_jobs = [j for j in detail["jobs"] if j["kind"] == "index_document"]
    assert [(j["status"], j["document_id"]) for j in index_jobs] == [
        ("succeeded", str(document.id))
    ]
    assert index_jobs[0]["started_at"] and index_jobs[0]["finished_at"]
    assert detail["latest_job"]["id"] == detail["jobs"][-1]["id"]
    listed = db_client.get(f"/api/cases/{document.case_id}/sources").json()["items"][0]
    assert listed["index_status"] == "indexed"

    page = db_client.get(f"/api/documents/{document.id}/chunks", params={"limit": 2}).json()
    assert page["total"] == doc["chunk_count"]
    assert [c["ordinal"] for c in page["items"]] == [0, 1]
    assert (page["chunker"], page["model"], page["model_digest"]) == (
        CHUNKER_NAME,
        "bge-m3",
        DIGEST,
    )
    first = page["items"][0]
    assert first["text"] == LONG_TEXT[first["char_start"] : first["char_end"]]
    rest = db_client.get(f"/api/documents/{document.id}/chunks", params={"offset": 2}).json()
    assert rest["items"][0]["ordinal"] == 2

    again = db_client.post(f"/api/documents/{document.id}/index")
    assert again.status_code == 202
    assert again.json()["documents"][0]["index_status"] == "indexing"


def test_reindex_needs_text_and_an_existing_document(
    db_client: TestClient, db_session: Session
) -> None:
    empty = parsed_document(db_session, "", parse_status="empty")
    response = db_client.post(f"/api/documents/{empty.id}/index")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "text_missing")
    assert db_client.post(f"/api/documents/{uuid.uuid4()}/index").status_code == 404
    assert db_client.get(f"/api/documents/{uuid.uuid4()}/chunks").status_code == 404


def test_retry_failed_requeues_every_failed_capture_in_the_case(
    db_client: TestClient, db_session: Session
) -> None:
    first = parsed_document(db_session)
    case_id = first.case_id
    source = make_source(db_session, case_id, status="captured")
    second = parsed_document(db_session, source=source)
    other_case = parsed_document(db_session)
    for document in (first, second, other_case):
        document.index_status = "failed"
    db_session.commit()

    response = db_client.post(f"/api/cases/{case_id}/index/retry-failed")

    assert (response.status_code, response.json()) == (202, {"queued": 2})
    assert fresh(db_session, other_case).index_status == "failed"
    assert fresh(db_session, first).index_status == "indexing"
    assert db_client.post(f"/api/cases/{case_id}/index/retry-failed").json() == {"queued": 0}


def test_index_jobs_do_not_block_fetching_again(db_client: TestClient, db_session: Session) -> None:
    document = parsed_document(db_session)
    queue_index(db_session, document)

    response = db_client.post(f"/api/sources/{document.source_id}/refetch")

    assert response.status_code == 202


# --- migration 0006 -------------------------------------------------------------------


def test_0006_queues_indexing_for_parsed_documents(clean_db: Engine) -> None:
    run_migrations(clean_db, "0005", downgrade=True)
    try:
        with Session(clean_db) as session:
            older = parsed_document(session, source=legacy_source(session))
            newer = parsed_document(session, source=legacy_source(session))
            empty = parsed_document(
                session, "", source=legacy_source(session), parse_status="empty"
            )
            for document, minutes in ((older, 10), (newer, 5)):
                document.captured_at = document.captured_at - timedelta(minutes=minutes)
            session.commit()
            ids = (older.id, newer.id, empty.id)

        run_migrations(clean_db)

        with Session(clean_db) as session:
            jobs = (
                session.execute(
                    text(
                        "SELECT document_id FROM ingestion_job WHERE kind = 'index_document'"
                        " ORDER BY next_attempt_at"
                    )
                )
                .scalars()
                .all()
            )
            assert jobs == [ids[0], ids[1]]  # older first; nothing for the empty one
            statuses = dict(session.execute(text("SELECT id, index_status FROM document")).all())
            assert (statuses[ids[0]], statuses[ids[2]]) == ("indexing", "not_indexed")

        run_migrations(clean_db, "0005", downgrade=True)
        with Session(clean_db) as session:
            assert session.scalar(text("SELECT count(*) FROM ingestion_job")) == 0
            assert (
                session.scalar(
                    text("SELECT count(*) FROM document WHERE index_status = 'indexing'")
                )
                == 0
            )
    finally:
        run_migrations(clean_db)


def test_unit_vectors_from_the_fake_are_valid() -> None:
    vector = FakeProvider().embed("x").vector
    assert math.isclose(sum(v * v for v in vector), 1.0)


def test_claims_take_turns_on_the_advisory_lock(
    db_session: Session, session_factory: sessionmaker[Session], clean_db: Engine
) -> None:
    """Two workers starting together raced into two index jobs in the live check; claims
    now wait for each other. The race itself is too narrow to reproduce here, so this
    checks the mechanism: a claim blocks while another holder has the lock."""
    queue_index(db_session, parsed_document(db_session))
    claimed: list[str | None] = []

    def claim() -> None:
        with session_factory() as session:
            job = queue.claim(session)
            claimed.append(job.kind if job else None)

    with clean_db.connect() as holder:
        holder.execute(select(func.pg_advisory_lock(queue.CLAIM_LOCK_KEY)))
        thread = threading.Thread(target=claim)
        thread.start()
        thread.join(0.5)
        assert thread.is_alive() and claimed == []  # waiting for the lock
        holder.execute(select(func.pg_advisory_unlock(queue.CLAIM_LOCK_KEY)))
        thread.join(5)

    assert claimed == ["index_document"]
