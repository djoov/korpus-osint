"""Retrieval, the answer job, and the inquiry API (RAG_DESIGN.md §10-13), against the
test database with fake models."""

import math
import re
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.jobs import queue
from app.jobs.models import IngestionJob, JobKind
from app.jobs.worker import Worker
from app.rag import indexing
from app.rag.answering import AnswerInquiryHandler, AnswerSettings
from app.rag.embeddings import Embedding, ModelError, ModelInfo
from app.rag.gate import ModelGate
from app.rag.indexing import IndexDocumentHandler, IndexProgress, enqueue_indexing
from app.rag.models import EMBEDDING_DIMENSION, Inquiry, InquiryExcerpt
from app.rag.ollama import Generation
from app.rag.progress import AnswerProgress
from app.rag.providers import ProviderChain
from app.rag.retrieval import retrieve
from app.sources.models import Document, Source
from tests.conftest import run_migrations
from tests.factories import make_case, make_source
from tests.test_indexing import parsed_document

VOCAB = ["banjir", "anggaran", "audit", "selisih", "kecamatan", "http", "cache", "resep", "nasi"]
FLOOD = (
    "Audit anggaran banjir 2025 menemukan selisih Rp 3 miliar di tiga kecamatan. "
    "Laporan audit menyebut selisih anggaran banjir terjadi pada pengadaan pompa."
)
HTTP = "HTTP caching lets a cache reuse a stored response. HTTP cache rules are in RFC 9111."


class KeywordEmbedder:
    """Vectors from keyword counts plus a small constant: related texts score high,
    unrelated ones low, like a real model but predictable."""

    def __init__(self, model: str = "bge-m3", digest: str = "d" * 64) -> None:
        self.model = model
        self.dimension = EMBEDDING_DIMENSION
        self._digest = digest

    def describe(self) -> ModelInfo:
        return ModelInfo(f"{self.model}:latest", self._digest, self.dimension, 8192, True)

    def embed(self, text: str) -> Embedding:
        lowered = text.lower()
        vector = [0.0] * self.dimension
        for i, word in enumerate(VOCAB):
            vector[i] = float(lowered.count(word))
        vector[-1] = 0.3
        norm = math.sqrt(sum(v * v for v in vector))
        return Embedding([v / norm for v in vector], max(1, len(text) // 4))


class FakeGeneration:
    name = "ollama"
    label = "Ollama"
    local = True
    num_predict = 700

    def __init__(
        self,
        reply: str
        | Callable[[str], str] = "Audit anggaran banjir menemukan selisih di tiga kecamatan [S1].",
        *,
        prompt_tokens: int = 1000,
        error: ModelError | None = None,
        gate: ModelGate | None = None,
    ) -> None:
        self.model = "gemma3:4b"
        self.num_ctx = 8192
        self._reply = reply
        self._prompt_tokens = prompt_tokens
        self._error = error
        self._gate = gate
        self.prompts: list[str] = []
        self.gate_busy: list[bool] = []
        self.on_part: Callable[[], None] | None = None

    def describe(self) -> ModelInfo:
        return ModelInfo("gemma3:4b", "g" * 64, None, 131072, False, ("completion", "vision"))

    def generate(
        self,
        system: str,
        user: str,
        *,
        num_predict: int,
        temperature: float = 0.1,
        on_text: Callable[[str, int], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
    ) -> Generation:
        self.prompts.append(user)
        if self._gate is not None:
            self.gate_busy.append(self._gate.busy)
        if self._error is not None:
            raise self._error
        text = self._reply(user) if callable(self._reply) else self._reply
        if on_text is not None:  # streamed word by word, as Ollama streams tokens
            words = text.split(" ")
            for n in range(1, len(words) + 1):
                on_text(" ".join(words[:n]), n)
                if self.on_part is not None:
                    self.on_part()
        return Generation(text, self._prompt_tokens, 20, False)


def run_all(
    factory: sessionmaker[Session],
    generation: FakeGeneration,
    gate: ModelGate,
    progress: AnswerProgress | None = None,
) -> int:
    embedder = KeywordEmbedder()
    worker = Worker(
        factory,
        {
            "index_document": IndexDocumentHandler(embedder, IndexProgress()),
            "answer_inquiry": AnswerInquiryHandler(
                embedder,
                generation,
                gate,
                AnswerSettings(),  # type: ignore[arg-type]
                progress=progress,
            ),
        },
        threads=0,
    )
    n = 0
    while worker.run_once():
        n += 1
    return n


def indexed_document(session: Session, body: str, *, case=None, source=None) -> Document:
    if source is None:
        case = case or make_case(session)
        source = make_source(session, case.id, status="captured", title=f"Sumber {body[:10]}")
    document = parsed_document(session, body, source=source)
    enqueue_indexing(session, document)
    session.commit()
    return document


def ask(session: Session, case_id: uuid.UUID, question: str) -> Inquiry:
    inquiry = Inquiry(case_id=case_id, question=question)
    session.add(inquiry)
    session.flush()
    queue.enqueue(session, JobKind.ANSWER_INQUIRY, case_id=case_id, inquiry_id=inquiry.id)
    session.commit()
    return inquiry


def fresh(session: Session, inquiry: Inquiry) -> Inquiry:
    session.expire_all()
    found = session.get(Inquiry, inquiry.id)
    assert found is not None
    return found


def excerpts_of(session: Session, inquiry: Inquiry) -> list[InquiryExcerpt]:
    return list(
        session.scalars(
            select(InquiryExcerpt)
            .where(InquiryExcerpt.inquiry_id == inquiry.id)
            .order_by(InquiryExcerpt.rank)
        )
    )


# --- the answer job ---------------------------------------------------------------------


def test_a_question_is_answered_with_checked_citations(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    http_source = make_source(db_session, flood.case_id, status="captured", title="HTTP")
    indexed_document(db_session, HTTP, source=http_source)
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir menurut audit?")
    gate = ModelGate()
    generation = FakeGeneration(
        "Audit anggaran banjir menemukan selisih [S1]. Sumber lain [S9].", gate=gate
    )

    run_all(session_factory, generation, gate)

    inquiry = fresh(db_session, inquiry)
    assert inquiry.status == "answered"
    assert inquiry.answer == "Audit anggaran banjir menemukan selisih [S1]. Sumber lain."
    assert inquiry.dropped_citations == 1
    assert (inquiry.llm_model, inquiry.llm_model_digest) == ("gemma3:4b", "g" * 64)
    assert (inquiry.embedding_model, inquiry.prompt_version) == ("bge-m3", "answer/2")
    assert inquiry.retrieval_params == {
        "top_k": 8,
        "per_source": 4,
        "min_score": 0.45,
        "relative_window": 0.08,
        "support_min_score": 0.6,
    }
    assert inquiry.prompt_tokens == 1000 and inquiry.duration_ms is not None
    assert inquiry.finished_at is not None and inquiry.insufficient_reason is None
    [first, *_] = excerpts_of(db_session, inquiry)
    assert (first.rank, first.cited, first.in_prompt) == (1, True, True)
    assert first.document_id == flood.id
    assert first.text == FLOOD[first.char_start : first.char_end]
    assert first.score > 0.8
    # answer/2: the excerpt in its boundaries, with a 12-hex-character request token.
    assert re.search(
        r"<<<EXCERPT S1 [0-9a-f]{12}>>>\n\(source: Sumber Audit angg\)", generation.prompts[0]
    )
    assert generation.gate_busy == [True] and not gate.busy  # indexing waited


def test_other_cases_are_never_searched(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    other = indexed_document(db_session, FLOOD)
    mine = indexed_document(db_session, HTTP)
    run_all(session_factory, FakeGeneration(), ModelGate())

    found = retrieve(
        db_session,
        mine.case_id,
        KeywordEmbedder().embed("selisih anggaran banjir").vector,
        model="bge-m3",
        top_k=8,
        per_source=4,
    )

    assert {e.document_id for e in found.excerpts} == {mine.id}
    assert other.id not in {e.document_id for e in found.excerpts}


def test_below_the_score_floor_the_model_is_not_called(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    inquiry = ask(db_session, flood.case_id, "Resep nasi goreng yang enak?")
    generation = FakeGeneration()

    run_all(session_factory, generation, ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert (inquiry.status, inquiry.insufficient_reason) == (
        "insufficient_evidence",
        "below_score_floor",
    )
    assert generation.prompts == []
    excerpts = excerpts_of(db_session, inquiry)
    assert excerpts and all(not e.in_prompt and not e.cited for e in excerpts)  # still shown


def test_a_case_without_indexed_sources(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    case = make_case(db_session)
    inquiry = ask(db_session, case.id, "Berapa selisih anggaran banjir?")

    run_all(session_factory, FakeGeneration(), ModelGate())

    assert fresh(db_session, inquiry).insufficient_reason == "no_indexed_sources"


@pytest.mark.parametrize(
    ("reply", "reason", "uncited"),
    [
        ("INSUFFICIENT_EVIDENCE", "model_declined", None),
        ("Wali kota bertanggung jawab.", "no_valid_citation", "Wali kota bertanggung jawab."),
        ("Putusan pengadilan [S7].", "no_valid_citation", "Putusan pengadilan."),
    ],
)
def test_answers_without_valid_citations_are_not_shown_as_answers(
    db_session: Session,
    session_factory: sessionmaker[Session],
    reply: str,
    reason: str,
    uncited: str | None,
) -> None:
    flood = indexed_document(db_session, FLOOD)
    inquiry = ask(
        db_session, flood.case_id, "Siapa yang bertanggung jawab atas selisih anggaran banjir?"
    )

    run_all(session_factory, FakeGeneration(reply), ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert (inquiry.status, inquiry.insufficient_reason) == ("insufficient_evidence", reason)
    assert inquiry.answer is None
    assert inquiry.uncited_output == uncited
    assert not any(e.cited for e in excerpts_of(db_session, inquiry))


def test_an_over_full_prompt_fails_instead_of_answering_from_part_of_it(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")

    run_all(session_factory, FakeGeneration(prompt_tokens=7600), ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert (inquiry.status, inquiry.error_code) == ("failed", "context_overflow")
    assert inquiry.answer is None


def test_a_transient_failure_is_retried(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())  # index first
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")
    down = ModelError("ollama_unavailable", "Ollama is not reachable.", transient=True)

    run_all(session_factory, FakeGeneration(error=down), ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert (inquiry.status, inquiry.error_code) == ("queued", "ollama_unavailable")
    db_session.execute(text("UPDATE ingestion_job SET next_attempt_at = now()"))
    db_session.commit()

    run_all(session_factory, FakeGeneration(), ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert (inquiry.status, inquiry.error_code) == ("answered", None)
    assert len(excerpts_of(db_session, inquiry)) >= 1  # the retry replaced the first attempt's


# --- retrieval rules ---------------------------------------------------------------------


def test_at_most_n_excerpts_per_source_and_best_first(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    long_flood = "\n\n".join([FLOOD * 8] * 6)  # one source, many matching chunks
    first = indexed_document(db_session, long_flood)
    case = first.case_id
    second_source = make_source(db_session, case, status="captured")
    second = indexed_document(db_session, FLOOD, source=second_source)
    run_all(session_factory, FakeGeneration(), ModelGate())

    found = retrieve(
        db_session,
        case,
        KeywordEmbedder().embed("selisih anggaran banjir").vector,
        model="bge-m3",
        top_k=8,
        per_source=2,
    )

    by_doc = [e.document_id for e in found.excerpts]
    assert by_doc.count(first.id) == 2 and second.id in by_doc
    scores = [e.score for e in found.excerpts]
    assert scores == sorted(scores, reverse=True)
    assert found.indexed_sources == 2 and found.digests == {"d" * 64}


def test_only_the_latest_indexed_capture_of_a_source_is_searched(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    older = indexed_document(db_session, FLOOD)
    source = older.source_id
    run_all(session_factory, FakeGeneration(), ModelGate())
    newer = indexed_document(
        db_session, FLOOD + " Revisi: selisih dikoreksi.", source=db_session.get(Source, source)
    )
    run_all(session_factory, FakeGeneration(), ModelGate())

    found = retrieve(
        db_session,
        older.case_id,
        KeywordEmbedder().embed("selisih anggaran banjir").vector,
        model="bge-m3",
        top_k=8,
        per_source=4,
    )

    assert {e.document_id for e in found.excerpts} == {newer.id}


def test_embeddings_of_other_models_are_ignored_and_mixed_digests_reported(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())
    db_session.execute(text("UPDATE chunk_embedding SET model = 'other-model'"))
    db_session.commit()
    vector = KeywordEmbedder().embed("selisih anggaran banjir").vector

    assert (
        retrieve(db_session, flood.case_id, vector, model="bge-m3", top_k=8, per_source=4).excerpts
        == []
    )

    db_session.execute(text("UPDATE chunk_embedding SET model = 'bge-m3'"))
    db_session.execute(
        text(
            "UPDATE chunk_embedding SET model_digest = 'e' || substr(model_digest, 2)"
            " WHERE chunk_id IN (SELECT id FROM chunk WHERE document_id = :d)"
        ),
        {"d": flood.id},
    )
    db_session.commit()
    other = make_source(db_session, flood.case_id, status="captured")
    indexed_document(db_session, HTTP + " banjir", source=other)
    run_all(session_factory, FakeGeneration(), ModelGate())

    found = retrieve(db_session, flood.case_id, vector, model="bge-m3", top_k=8, per_source=4)
    assert len(found.digests) == 2


# --- API --------------------------------------------------------------------------------


def test_api_asks_lists_and_reads_answers(
    db_client: TestClient, db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())

    response = db_client.post(
        f"/api/cases/{flood.case_id}/inquiries",
        json={"question": "  Berapa selisih anggaran banjir?  "},
    )
    assert response.status_code == 202
    created = response.json()
    assert (created["status"], created["question"], created["excerpts"]) == (
        "queued",
        "Berapa selisih anggaran banjir?",
        [],
    )
    job = db_session.scalars(
        select(IngestionJob).where(IngestionJob.kind == "answer_inquiry")
    ).one()
    assert str(job.inquiry_id) == created["id"]

    run_all(session_factory, FakeGeneration(), ModelGate())

    detail = db_client.get(f"/api/inquiries/{created['id']}").json()
    assert detail["status"] == "answered"
    [check] = detail["citation_checks"]
    assert check["lexical"] == 1.0 and check["supported"] is True
    assert detail["answer"] == "Audit anggaran banjir menemukan selisih di tiga kecamatan [S1]."
    first = detail["excerpts"][0]
    assert (first["label"], first["cited"], first["in_prompt"]) == ("S1", True, True)
    assert first["source_title"] == "Sumber Audit angg"
    assert first["source_id"] == str(flood.source_id)
    assert first["text"] == FLOOD[first["char_start"] : first["char_end"]]

    db_client.post(f"/api/cases/{flood.case_id}/inquiries", json={"question": "Kedua?"})
    listed = db_client.get(f"/api/cases/{flood.case_id}/inquiries").json()
    assert listed["total"] == 2
    assert [i["question"] for i in listed["items"]] == ["Kedua?", "Berapa selisih anggaran banjir?"]


@pytest.mark.parametrize("question", ["", "   ", "x" * 1001])
def test_api_refuses_empty_or_long_questions(
    db_client: TestClient, db_session: Session, question: str
) -> None:
    case = make_case(db_session)
    response = db_client.post(f"/api/cases/{case.id}/inquiries", json={"question": question})
    assert response.status_code == 422


def test_api_refuses_questions_in_archived_or_unknown_cases(
    db_client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session, status="archived", archived_at=datetime.now(UTC))
    response = db_client.post(f"/api/cases/{case.id}/inquiries", json={"question": "Apa?"})
    assert (response.status_code, response.json()["error"]["code"]) == (409, "case_archived")
    assert db_client.get(f"/api/cases/{case.id}/inquiries").status_code == 200  # history stays
    unknown = uuid.uuid4()
    assert (
        db_client.post(f"/api/cases/{unknown}/inquiries", json={"question": "Apa?"}).status_code
        == 404
    )
    assert db_client.get(f"/api/inquiries/{unknown}").status_code == 404


def test_citations_survive_reindexing(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")
    run_all(session_factory, FakeGeneration(), ModelGate())

    enqueue_indexing(db_session, db_session.get(Document, flood.id))
    db_session.commit()
    run_all(session_factory, FakeGeneration(), ModelGate())

    [first, *_] = excerpts_of(db_session, fresh(db_session, inquiry))
    assert first.chunk_id is None  # the chunk was replaced
    assert first.cited and first.text == FLOOD[first.char_start : first.char_end]


def test_generation_status(db_client: TestClient) -> None:
    state = db_client.app.state  # type: ignore[attr-defined]
    state.generation_chain = ProviderChain([FakeGeneration()])
    body = db_client.get("/api/system/generation").json()
    assert (body["ready"], body["next_provider"], body["next_model"], body["problems"]) == (
        True,
        "ollama",
        "gemma3:4b",
        [],
    )
    assert body["without_key"] == ["groq", "gemini"]  # listed by default, no key in tests
    [local] = body["providers"]
    assert (local["local"], local["ready"], local["resting_s"]) == (True, True, None)

    class Missing(FakeGeneration):
        def describe(self) -> ModelInfo:
            raise ModelError("model_missing", "Run: ollama pull gemma3:4b")

    state.generation_chain = ProviderChain([Missing()])
    body = db_client.get("/api/system/generation").json()
    assert body["ready"] is False and body["problems"][0]["code"] == "model_missing"


def test_generation_status_names_the_next_provider_and_resting_ones(
    db_client: TestClient,
) -> None:
    now = [0.0]
    cloud = FakeCloud("groq")
    chain = ProviderChain([cloud, FakeGeneration()], clock=lambda: now[0])
    chain.failed(cloud, ModelError("rate_limited", "quota", transient=True, retry_after_s=42))
    db_client.app.state.generation_chain = chain  # type: ignore[attr-defined]

    body = db_client.get("/api/system/generation").json()
    assert (body["ready"], body["next_provider"]) == (True, "ollama")
    groq = body["providers"][0]
    assert (groq["ready"], groq["resting_s"], groq["rest_code"]) == (False, 42.0, "rate_limited")

    now[0] = 50.0
    assert db_client.get("/api/system/generation").json()["next_provider"] == "groq"


# --- indexing waits while an answer is generated ------------------------------------------


def test_indexing_pauses_while_an_answer_is_generated(
    db_session: Session,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(indexing, "GATE_WAIT_S", 0.05)
    extended: list[int] = []
    real = queue.extend_lease
    monkeypatch.setattr(queue, "extend_lease", lambda s, j, *a: extended.append(1) or real(s, j))
    document = indexed_document(db_session, FLOOD)
    gate = ModelGate()
    handler = IndexDocumentHandler(KeywordEmbedder(), IndexProgress(), gate=gate)
    worker = Worker(session_factory, {"index_document": handler}, threads=0)

    with gate.generating():
        thread = threading.Thread(target=worker.run_once)
        thread.start()
        time.sleep(0.3)
        assert thread.is_alive()  # waiting for the answer to finish
        assert extended  # and keeping its lease meanwhile
    thread.join(10)

    db_session.expire_all()
    assert db_session.get(Document, document.id).index_status == "indexed"


# --- migration 0007 ------------------------------------------------------------------------


def test_0007_downgrade_removes_questions_and_their_jobs(
    clean_db: Engine, session_factory: sessionmaker[Session]
) -> None:
    with Session(clean_db) as session:
        case = make_case(session)
        ask(session, case.id, "Apa?")
    run_migrations(clean_db, "0006", downgrade=True)
    try:
        with Session(clean_db) as session:
            tables = session.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).all()
            assert "inquiry" not in tables and "inquiry_context" not in tables
            assert session.scalar(text("SELECT count(*) FROM ingestion_job")) == 0
    finally:
        run_migrations(clean_db)


def test_unit_check_of_the_fake_embedder() -> None:
    e = KeywordEmbedder()
    related = sum(
        a * b
        for a, b in zip(
            e.embed(FLOOD).vector, e.embed("selisih anggaran banjir").vector, strict=True
        )
    )
    unrelated = sum(
        a * b for a, b in zip(e.embed(FLOOD).vector, e.embed("resep nasi").vector, strict=True)
    )
    assert related > 0.8 > 0.45 > unrelated


# --- 4B: relative window and citation support ----------------------------------------


def test_only_excerpts_close_to_the_best_go_to_the_model(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    weaker = make_source(db_session, flood.case_id, status="captured", title="Lemah")
    indexed_document(db_session, "Banjir kecil terjadi di sungai.", source=weaker)
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir menurut audit?")
    generation = FakeGeneration()

    run_all(session_factory, generation, ModelGate())

    excerpts = excerpts_of(db_session, fresh(db_session, inquiry))
    assert len(excerpts) == 2
    best, weak = excerpts
    assert best.in_prompt and not weak.in_prompt  # retrieved, shown, not given
    assert best.score - weak.score > 0.08
    assert "Banjir kecil" not in generation.prompts[0]
    assert fresh(db_session, inquiry).retrieval_params["relative_window"] == 0.08


def test_each_cited_sentence_is_checked_against_its_passage(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    http = make_source(db_session, flood.case_id, status="captured", title="HTTP")
    indexed_document(db_session, HTTP + " Audit anggaran banjir.", source=http)
    inquiry = ask(db_session, flood.case_id, "Apa temuan audit anggaran banjir?")
    reply = (
        "Audit anggaran banjir menemukan selisih di kecamatan [S1]. "
        "HTTP cache rules apply to stored responses [S1]."
    )

    run_all(session_factory, FakeGeneration(reply), ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert inquiry.status == "answered"
    supported, misattributed = inquiry.citation_checks
    assert (supported["supported"], misattributed["supported"]) == (True, False)
    assert supported["labels"] == [1] and supported["score"] > 0.6 > misattributed["score"]
    assert inquiry.answer[supported["start"] : supported["end"]].startswith("Audit anggaran")
    assert inquiry.answer[misattributed["start"] : misattributed["end"]].startswith("HTTP cache")
    assert inquiry.unsupported_citations == 1


def test_an_answer_whose_citations_all_fail_the_check_is_not_shown(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")

    run_all(
        session_factory, FakeGeneration("HTTP cache rules apply to responses [S1]."), ModelGate()
    )

    inquiry = fresh(db_session, inquiry)
    assert (inquiry.status, inquiry.insufficient_reason) == (
        "insufficient_evidence",
        "unsupported_citations",
    )
    assert inquiry.answer is None
    assert inquiry.uncited_output == "HTTP cache rules apply to responses [S1]."
    assert inquiry.unsupported_citations == 1


def test_a_short_list_answer_is_supported_by_its_words(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    """Calibration: "GET, HEAD, OPTIONS, and TRACE [S2]" was hidden by a whole-passage
    comparison although the passage says exactly that."""
    flood = indexed_document(db_session, FLOOD)
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")

    run_all(session_factory, FakeGeneration("Rp 3 miliar, tiga kecamatan [S1]."), ModelGate())

    inquiry = fresh(db_session, inquiry)
    [check] = inquiry.citation_checks
    assert check["lexical"] == 1.0 and check["supported"] is True
    assert inquiry.status == "answered"


def test_a_name_from_another_excerpt_or_a_missing_number_is_unsupported(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    """R10 (THREAT_MODEL.md): a sentence close to its passage that swaps in a name from
    another given excerpt, or a figure the passage lacks, is not supported."""
    flood = indexed_document(db_session, FLOOD)
    other = make_source(db_session, flood.case_id, status="captured", title="Laporan lain")
    indexed_document(
        db_session,
        "Audit anggaran banjir oleh Inspektorat Wilayah menemukan selisih pengadaan pompa.",
        source=other,
    )
    inquiry = ask(db_session, flood.case_id, "Apa temuan audit anggaran banjir?")
    reply = (
        "Audit anggaran banjir 2025 menemukan selisih Rp 3 miliar di tiga kecamatan [S2]. "
        "Inspektorat menemukan selisih anggaran banjir pada pengadaan pompa [S2]. "
        "Audit anggaran banjir 2025 menemukan selisih Rp 30 miliar [S2]."
    )

    run_all(session_factory, FakeGeneration(reply), ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert [e.in_prompt for e in excerpts_of(db_session, inquiry)] == [True, True]
    labels = {e.rank: e.text for e in excerpts_of(db_session, inquiry)}
    # The keyword embedder ranks the Inspektorat report first: S2 is the flood audit.
    assert "Rp 3 miliar" in labels[2] and "Inspektorat" in labels[1]
    correct, wrong_name, wrong_number = inquiry.citation_checks
    assert correct["supported"] is True
    assert (correct["names_elsewhere"], correct["numbers_missing"]) == ([], [])
    assert wrong_name["names_elsewhere"] == ["Inspektorat"] and wrong_name["supported"] is False
    assert wrong_number["numbers_missing"] == ["30"] and wrong_number["supported"] is False
    assert inquiry.status == "answered" and inquiry.unsupported_citations == 2


def test_a_one_word_answer_is_checked_and_shown(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    inquiry = ask(db_session, flood.case_id, "Di mana selisih anggaran banjir ditemukan?")

    run_all(session_factory, FakeGeneration("Kecamatan [S1]"), ModelGate())

    inquiry = fresh(db_session, inquiry)
    assert inquiry.status == "answered" and inquiry.answer == "Kecamatan [S1]"
    [check] = inquiry.citation_checks
    assert check["lexical"] == 1.0 and check["supported"] is True


# --- progress while answering (RAG_DESIGN.md §13.1) -------------------------------------


def test_progress_shows_each_step_and_the_draft_while_answering(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())  # index
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")
    progress = AnswerProgress()
    generation = FakeGeneration("Audit anggaran banjir menemukan selisih [S1].")
    seen = []
    generation.on_part = lambda: seen.append(progress.get(inquiry.id))

    run_all(session_factory, generation, ModelGate(), progress)

    first, *_, last = seen
    assert first is not None and last is not None
    assert [s.key for s in first.steps] == ["search", "read", "write"]
    search, read, write = first.steps
    assert not search.running and search.counts["passages"] >= 1
    assert search.counts["sources"] == 1 and search.counts["best"] > 0.8
    assert not read.running and read.counts == {"passages": 1}
    assert write.running and write.counts == {"tokens": 1}
    assert (first.draft, last.draft) == ("Audit", "Audit anggaran banjir menemukan selisih [S1].")
    assert last.steps[-1].counts == {"tokens": 6}

    final = progress.get(inquiry.id)  # kept until the worker commits the status
    assert final is not None and final.steps[-1].key == "check"
    assert not any(s.running for s in final.steps)
    assert final.steps[-1].counts == {"citations": 1, "statements": 1, "supported": 1}
    assert fresh(db_session, inquiry).status == "answered"


def test_progress_below_the_floor_has_only_the_search(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())
    inquiry = ask(db_session, flood.case_id, "Siapa juara piala dunia?")
    progress = AnswerProgress()

    run_all(session_factory, FakeGeneration(), ModelGate(), progress)

    assert fresh(db_session, inquiry).insufficient_reason == "below_score_floor"
    snapshot = progress.get(inquiry.id)
    assert snapshot is not None and [s.key for s in snapshot.steps] == ["search"]
    assert snapshot.draft is None


def test_ended_progress_is_dropped_later() -> None:
    now = [0.0]
    progress = AnswerProgress(clock=lambda: now[0])
    old, new = uuid.uuid4(), uuid.uuid4()
    progress.start(old)
    progress.step(old, "search", passages=3)
    now[0] = 2.0
    progress.end(old)
    snapshot = progress.get(old)
    assert snapshot is not None and snapshot.steps[0].elapsed_ms == 2000
    now[0] = 30.0
    progress.start(new)
    assert progress.get(old) is not None  # a poll may still need it
    now[0] = 100.0
    progress.start(uuid.uuid4())
    assert progress.get(old) is None and progress.get(new) is not None  # new has not ended


def test_api_shows_progress_only_while_the_question_is_pending(
    db_client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)
    db_session.commit()
    created = db_client.post(f"/api/cases/{case.id}/inquiries", json={"question": "Apa?"}).json()
    assert created["progress"] is None
    registry: AnswerProgress = db_client.app.state.answer_progress  # type: ignore[attr-defined]
    inquiry_id = uuid.UUID(created["id"])
    registry.start(inquiry_id)
    registry.step(inquiry_id, "write", tokens=3)
    registry.draft(inquiry_id, "Draf jawaban")

    body = db_client.get(f"/api/inquiries/{created['id']}").json()
    assert body["progress"]["draft"] == "Draf jawaban"
    [step] = body["progress"]["steps"]
    assert (step["key"], step["running"], step["counts"]) == ("write", True, {"tokens": 3})

    inquiry = db_session.get(Inquiry, inquiry_id)
    assert inquiry is not None
    inquiry.status = "answered"
    db_session.commit()
    assert db_client.get(f"/api/inquiries/{created['id']}").json()["progress"] is None


# --- cloud providers and the chain (ADR-0007) ---------------------------------------------


class FakeCloud(FakeGeneration):
    local = False
    num_predict = 2048

    def __init__(self, name: str, *args: object, thinking: str = "", **kw: object) -> None:
        super().__init__(*args, **kw)  # type: ignore[arg-type]
        self.name = name  # type: ignore[misc]
        self.label = name.title()  # type: ignore[misc]
        self.model = f"{name}-model"
        self.num_ctx = 32_768
        self._thinking = thinking
        self.described = 0

    def describe(self) -> ModelInfo:
        self.described += 1
        return ModelInfo(self.model, "", None, None, False, ("completion",))

    def generate(self, system: str, user: str, **kw: object) -> Generation:  # type: ignore[override]
        on_reasoning = kw.get("on_reasoning")
        if self._thinking and callable(on_reasoning):
            on_reasoning(self._thinking)
        result = super().generate(system, user, **kw)  # type: ignore[arg-type]
        return Generation(result.text, None, 12, False, reasoning=self._thinking)


def run_with_chain(
    factory: sessionmaker[Session], chain: ProviderChain, gate: ModelGate, progress=None
) -> None:
    worker = Worker(
        factory,
        {
            "index_document": IndexDocumentHandler(KeywordEmbedder(), IndexProgress()),
            "answer_inquiry": AnswerInquiryHandler(
                KeywordEmbedder(), chain, gate, AnswerSettings(), progress=progress
            ),
        },
        threads=0,
    )
    while worker.run_once():
        pass


def test_the_first_cloud_provider_answers_without_pausing_indexing(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")
    gate = ModelGate()
    groq = FakeCloud("groq", gate=gate, thinking="Excerpt S1 mentions the audit.")
    local = FakeGeneration(gate=gate)
    progress = AnswerProgress()

    run_with_chain(session_factory, ProviderChain([groq, local]), gate, progress)

    inquiry = fresh(db_session, inquiry)
    assert inquiry.status == "answered"
    assert (inquiry.llm_provider, inquiry.llm_model, inquiry.llm_model_digest) == (
        "groq",
        "groq-model",
        None,
    )
    assert inquiry.llm_attempts is None and inquiry.prompt_tokens is None
    assert inquiry.reasoning == "Excerpt S1 mentions the audit."
    assert groq.gate_busy == [False] and local.prompts == []  # the GPU stays free
    assert groq.described == 0  # not looked up before answering: no extra request
    snapshot = progress.get(inquiry.id)
    assert snapshot is not None and snapshot.model is not None
    assert (snapshot.model.provider, snapshot.model.local) == ("groq", False)
    assert [s.key for s in snapshot.steps] == ["search", "read", "think", "write", "check"]


def test_a_failing_provider_hands_over_and_rests(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())
    first = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")
    now = [0.0]
    groq = FakeCloud(
        "groq", error=ModelError("rate_limited", "quota", transient=True, retry_after_s=30)
    )
    gemini = FakeCloud("gemini", error=ModelError("cloud_auth", "bad key"))
    local = FakeGeneration()
    chain = ProviderChain([groq, gemini, local], clock=lambda: now[0])
    progress = AnswerProgress()

    run_with_chain(session_factory, chain, ModelGate(), progress)

    answered = fresh(db_session, first)
    assert (answered.status, answered.llm_provider) == ("answered", "ollama")
    assert answered.llm_attempts == [
        {"provider": "groq", "model": "groq-model", "error": "rate_limited"},
        {"provider": "gemini", "model": "gemini-model", "error": "cloud_auth"},
    ]
    snapshot = progress.get(first.id)
    assert snapshot is not None
    assert [(f.provider, f.code) for f in snapshot.failed] == [
        ("groq", "rate_limited"),
        ("gemini", "cloud_auth"),
    ]
    assert [s.key for s in snapshot.steps].count("read") == 3

    # The next question skips both while they rest; Groq is back after its Retry-After.
    second = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir lagi?")
    run_with_chain(session_factory, chain, ModelGate())
    assert len(groq.prompts) == 1 and len(gemini.prompts) == 1
    assert fresh(db_session, second).llm_attempts is None
    now[0] = 31.0
    assert [p.name for p in chain.available()] == ["groq", "ollama"]


def test_when_every_provider_fails_the_job_is_retried(
    db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())
    inquiry = ask(db_session, flood.case_id, "Berapa selisih anggaran banjir?")
    groq = FakeCloud("groq", error=ModelError("cloud_unavailable", "down", transient=True))
    local = FakeGeneration(error=ModelError("ollama_unavailable", "down", transient=True))

    worker = Worker(
        session_factory,
        {
            "answer_inquiry": AnswerInquiryHandler(
                KeywordEmbedder(), ProviderChain([groq, local]), ModelGate(), AnswerSettings()
            )
        },
        threads=0,
    )
    worker.run_once()

    inquiry = fresh(db_session, inquiry)
    assert (inquiry.status, inquiry.error_code) == ("queued", "ollama_unavailable")


def test_a_chain_of_resting_clouds_only_retries_later() -> None:
    cloud = FakeCloud("groq")
    chain = ProviderChain([cloud], clock=lambda: 0.0)
    chain.failed(cloud, ModelError("cloud_unavailable", "down", transient=True))
    assert chain.available() == []
    chain.failed(FakeGeneration(), ModelError("ollama_unavailable", "down", transient=True))
    assert chain.rest(cloud) is not None and chain.rest(cloud).code == "cloud_unavailable"  # type: ignore[union-attr]


def test_question_specific_failures_do_not_rest() -> None:
    cloud = FakeCloud("groq")
    chain = ProviderChain([cloud], clock=lambda: 0.0)
    chain.failed(cloud, ModelError("input_too_long", "413"))
    chain.failed(cloud, ModelError("generation_invalid", "empty"))
    assert chain.available() == [cloud]


def test_api_reports_the_provider_attempts_and_reasoning(
    db_client: TestClient, db_session: Session, session_factory: sessionmaker[Session]
) -> None:
    flood = indexed_document(db_session, FLOOD)
    run_all(session_factory, FakeGeneration(), ModelGate())
    created = db_client.post(
        f"/api/cases/{flood.case_id}/inquiries", json={"question": "Berapa selisih anggaran?"}
    ).json()
    groq = FakeCloud("groq", error=ModelError("rate_limited", "quota", transient=True))
    gemini = FakeCloud("gemini", thinking="S1 says so.")
    run_with_chain(session_factory, ProviderChain([groq, gemini]), ModelGate())

    body = db_client.get(f"/api/inquiries/{created['id']}").json()
    assert (body["llm_provider"], body["llm_model"], body["reasoning"]) == (
        "gemini",
        "gemini-model",
        "S1 says so.",
    )
    assert body["llm_attempts"] == [
        {"provider": "groq", "model": "groq-model", "error": "rate_limited"}
    ]


def test_0009_records_old_answers_as_local(
    clean_db: Engine, session_factory: sessionmaker[Session]
) -> None:
    run_migrations(clean_db, "0008", downgrade=True)
    try:
        with Session(clean_db) as session:
            case = make_case(session)
            session.commit()
            session.execute(
                text(
                    "INSERT INTO inquiry (id, case_id, question, status, answer_truncated,"
                    " dropped_citations, unsupported_citations, mixed_digests, llm_model,"
                    " created_at, updated_at) VALUES (:id, :case, 'Apa?', 'answered', false,"
                    " 0, 0, false, 'gemma3:4b', now(), now())"
                ),
                {"id": uuid.uuid4(), "case": case.id},
            )
            session.commit()
        run_migrations(clean_db)
        with Session(clean_db) as session:
            assert session.scalar(text("SELECT llm_provider FROM inquiry")) == "ollama"
    finally:
        run_migrations(clean_db)
