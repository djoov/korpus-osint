"""Answering a case-scoped question in the background (RAG_DESIGN.md §10-13).

Steps, with the inquiry's status visible to the UI between them:
1. `retrieving`: embed the question, search the case, store every excerpt with its score.
2. Below the score floor (or nothing indexed): `insufficient_evidence`, no model call.
3. `generating`: the best excerpts that fit the context window go to the model, while
   indexing waits (one model on the GPU at a time).
4. Citations are checked: invalid ones are removed and counted; no valid citation means
   `insufficient_evidence` with the model's text kept as uncited output.
While it runs, the steps, their counts, and the draft are kept in memory for the UI
(`progress.py`). A retried job starts again from step 1. Logs carry ids, timings,
counts, and scores, never the question or the answer.
"""

import logging
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.jobs.queue import ClaimedJob, JobError
from app.rag.citations import check_citations
from app.rag.embeddings import EmbeddingProvider, ModelError
from app.rag.gate import ModelGate
from app.rag.models import Inquiry, InquiryExcerpt, InquiryStatus, InsufficientReason
from app.rag.ollama import Generation
from app.rag.progress import AnswerProgress
from app.rag.prompt import PROMPT_VERSION, SYSTEM, build_user_message, select_for_prompt
from app.rag.providers import GenerationProvider, ProviderChain
from app.rag.retrieval import Excerpt, retrieve
from app.rag.support import (
    LEXICAL_MIN,
    claims,
    cosine,
    lexical_coverage,
    missing_numbers,
    names_elsewhere,
    passage_sentences,
)

logger = logging.getLogger("korpus.answer")


@dataclass(frozen=True)
class AnswerSettings:
    top_k: int = 8
    per_source: int = 4
    min_score: float = 0.45
    relative_window: float = 0.08
    support_min_score: float = 0.6


def _job_error(error: ModelError) -> JobError:
    return JobError(error.code, error.detail, transient=error.transient)


def _as_given(excerpt: Excerpt) -> str:
    """An excerpt's text with its provenance (title, publisher, publication date, page),
    as the model saw them."""
    parts = [
        excerpt.source_title or excerpt.original_filename or excerpt.source_url or "",
        excerpt.source_name or "",
        excerpt.published_at.date().isoformat() if excerpt.published_at else "",
        str(excerpt.page) if excerpt.page is not None else "",
        excerpt.text,
    ]
    return " ".join(p for p in parts if p)


class AnswerInquiryHandler:
    def __init__(
        self,
        embeddings: EmbeddingProvider,
        generation: ProviderChain | GenerationProvider,
        gate: ModelGate,
        settings: AnswerSettings,
        *,
        clock: Callable[[], float] = time.monotonic,
        progress: AnswerProgress | None = None,
    ) -> None:
        self._embeddings = embeddings
        self._progress = progress or AnswerProgress()
        self._chain = (
            generation if isinstance(generation, ProviderChain) else ProviderChain([generation])
        )
        self._gate = gate
        self._settings = settings
        self._clock = clock

    def run(self, session: Session, job: ClaimedJob) -> None:
        inquiry = session.get(Inquiry, job.inquiry_id)
        if inquiry is None:
            raise JobError("inquiry_missing", "The question no longer exists.")
        self._progress.start(inquiry.id)
        try:
            self._answer(session, inquiry)
        finally:
            self._progress.end(inquiry.id)

    def _answer(self, session: Session, inquiry: Inquiry) -> None:
        progress = self._progress
        started = self._clock()
        log = {"inquiry_id": str(inquiry.id), "case_id": str(inquiry.case_id)}
        settings = self._settings

        # A retry starts over.
        session.execute(delete(InquiryExcerpt).where(InquiryExcerpt.inquiry_id == inquiry.id))
        self._set_status(inquiry, InquiryStatus.RETRIEVING)
        inquiry.retrieval_params = {
            "top_k": settings.top_k,
            "per_source": settings.per_source,
            "min_score": settings.min_score,
            "relative_window": settings.relative_window,
            "support_min_score": settings.support_min_score,
        }
        inquiry.embedding_model = self._embeddings.model
        session.commit()

        progress.step(inquiry.id, "search")
        try:
            query = self._embeddings.embed(inquiry.question)
        except ModelError as error:
            raise _job_error(error) from error
        found = retrieve(
            session,
            inquiry.case_id,
            query.vector,
            model=self._embeddings.model,
            top_k=settings.top_k,
            per_source=settings.per_source,
        )
        retrieved_at = self._clock()
        excerpts = found.excerpts
        inquiry.mixed_digests = len(found.digests) > 1
        top = excerpts[0].score if excerpts else None
        progress.count(
            inquiry.id,
            passages=len(excerpts),
            sources=len({e.source_id for e in excerpts}),
            **({"best": round(top, 4)} if top is not None else {}),
        )

        if not excerpts or top is None or top < settings.min_score:
            self._store_excerpts(session, inquiry, excerpts, given=0, cited=frozenset())
            reason = (
                InsufficientReason.NO_INDEXED_SOURCES
                if found.indexed_sources == 0
                else InsufficientReason.BELOW_SCORE_FLOOR
            )
            self._finish(inquiry, InquiryStatus.INSUFFICIENT_EVIDENCE, started, reason=reason)
            logger.info(
                "inquiry answered without the model",
                extra=log | {"reason": reason.value, "excerpts": len(excerpts), "top_score": top},
            )
            return

        # Only excerpts close to the best one go to the model: weaker ones on a different
        # subject led the 4B model to answer from them (live check, RAG_DESIGN.md §10).
        close = [e for e in excerpts if e.score >= top - settings.relative_window]
        inquiry.prompt_version = PROMPT_VERSION
        self._set_status(inquiry, InquiryStatus.GENERATING)
        session.commit()

        # The first provider that answers wins; a failed one hands over to the next
        # (providers.py). Each one gets as many excerpts as fit its context.
        attempts: list[dict[str, str]] = []
        last_error: ModelError | None = None
        result: tuple[GenerationProvider, Generation, str | None, int] | None = None
        for provider in self._chain.available():
            given = select_for_prompt(
                close,
                inquiry.question,
                num_ctx=provider.num_ctx,
                num_predict=provider.num_predict,
            )
            self._store_excerpts(session, inquiry, excerpts, given=given, cited=frozenset())
            try:
                generated, digest = self._generate(inquiry, provider, excerpts[:given])
            except ModelError as error:
                self._chain.failed(provider, error)
                attempts.append(
                    {"provider": provider.name, "model": provider.model, "error": error.code}
                )
                progress.failed(inquiry.id, provider.name, provider.label, error.code)
                logger.warning(
                    "answering model failed",
                    extra=log | {"provider": provider.name, "code": error.code},
                )
                last_error = error
                continue
            result = (provider, generated, digest, given)
            break
        inquiry.llm_attempts = attempts or None
        if result is None:
            if last_error is None:
                raise JobError(
                    "providers_resting",
                    "Every answering model failed recently; the question is tried again later.",
                    transient=True,
                )
            raise _job_error(last_error)
        provider, generated, digest, given = result
        prompt_excerpts = excerpts[:given]
        generated_at = self._clock()
        inquiry.llm_provider = provider.name
        inquiry.llm_model = provider.model
        inquiry.llm_model_digest = digest
        inquiry.reasoning = generated.reasoning or None

        # Ollama drops the start of an over-long prompt silently; a cloud API refuses it.
        if (
            provider.local
            and generated.prompt_tokens is not None
            and generated.prompt_tokens >= provider.num_ctx - provider.num_predict
        ):
            raise JobError(
                "context_overflow",
                f"The prompt used {generated.prompt_tokens} of {provider.num_ctx} "
                "context tokens; the model may not have seen all excerpts.",
            )
        progress.step(inquiry.id, "check")
        checked = check_citations(generated.text, given)
        inquiry.prompt_tokens = generated.prompt_tokens
        inquiry.output_tokens = generated.output_tokens
        inquiry.answer_truncated = generated.truncated
        inquiry.dropped_citations = checked.dropped
        self._mark_cited(session, inquiry, checked.cited)
        checks = self._check_support(checked.text, prompt_excerpts) if checked.cited else []
        inquiry.citation_checks = checks or None
        inquiry.unsupported_citations = sum(not c["supported"] for c in checks)
        progress.count(
            inquiry.id,
            citations=len(checked.cited),
            statements=len(checks),
            supported=len(checks) - inquiry.unsupported_citations,
        )

        # Valid citations but no sentence to check (cannot happen with one-word claims,
        # kept as a guard): the citations alone decide, as before the support check.
        if checked.cited and (not checks or any(c["supported"] for c in checks)):
            inquiry.answer = checked.text
            self._finish(inquiry, InquiryStatus.ANSWERED, started)
        elif checked.cited:
            # Every cited sentence is far from the passage it cites: not shown as an answer.
            inquiry.uncited_output = checked.text
            self._finish(
                inquiry,
                InquiryStatus.INSUFFICIENT_EVIDENCE,
                started,
                reason=InsufficientReason.UNSUPPORTED_CITATIONS,
            )
        elif checked.declined:
            self._finish(
                inquiry,
                InquiryStatus.INSUFFICIENT_EVIDENCE,
                started,
                reason=InsufficientReason.MODEL_DECLINED,
            )
        else:
            inquiry.uncited_output = checked.text or generated.text
            self._finish(
                inquiry,
                InquiryStatus.INSUFFICIENT_EVIDENCE,
                started,
                reason=InsufficientReason.NO_VALID_CITATION,
            )
        if checked.dropped:
            logger.warning(
                "model cited excerpts it was not given", extra=log | {"dropped": checked.dropped}
            )
        logger.info(
            "inquiry finished",
            extra=log
            | {
                "status": inquiry.status,
                "excerpts": len(excerpts),
                "given": given,
                "cited": len(checked.cited),
                "unsupported": inquiry.unsupported_citations,
                "top_score": round(top, 4),
                "prompt_tokens": generated.prompt_tokens,
                "output_tokens": generated.output_tokens,
                "retrieve_ms": round((retrieved_at - started) * 1000),
                "generate_ms": round((generated_at - retrieved_at) * 1000),
                "provider": provider.name,
                "model": provider.model,
                "failed_providers": len(attempts),
            },
        )

    def on_failure(
        self, session: Session, job: ClaimedJob, error: JobError, will_retry: bool
    ) -> None:
        inquiry = session.get(Inquiry, job.inquiry_id)
        if inquiry is None:
            return
        inquiry.error_code = error.code
        inquiry.error_detail = error.detail or None
        if will_retry:
            self._set_status(inquiry, InquiryStatus.QUEUED)
        else:
            inquiry.status = InquiryStatus.FAILED.value
            inquiry.finished_at = utcnow()
            inquiry.updated_at = inquiry.finished_at

    # --- helpers ------------------------------------------------------------------

    def _generate(
        self, inquiry: Inquiry, provider: GenerationProvider, given: list[Excerpt]
    ) -> tuple[Generation, str | None]:
        """One provider's answer, streamed into the progress. Returns the model digest
        when the provider reports one (local models)."""
        progress = self._progress
        digest = None
        if provider.local:
            model = provider.describe()
            if model.capabilities is not None and "completion" not in model.capabilities:
                raise ModelError(
                    "model_not_generative", f"Model {model.name!r} cannot generate text."
                )
            digest = model.digest or None
        progress.use(
            inquiry.id, provider.name, provider.label, provider.model, local=provider.local
        )
        # Until the first token the model is loading (local) and reading the excerpts.
        progress.step(inquiry.id, "read", passages=len(given))
        stage = "read"

        def on_reasoning(text: str) -> None:
            nonlocal stage
            if stage == "read":
                stage = "think"
                progress.step(inquiry.id, "think")
            progress.reasoning(inquiry.id, text)

        def on_text(text: str, tokens: int) -> None:
            nonlocal stage
            if stage != "write":
                stage = "write"
                progress.step(inquiry.id, "write")
            progress.count(inquiry.id, tokens=tokens)
            progress.draft(inquiry.id, text)

        # Only a local model needs the GPU that indexing uses.
        with self._gate.generating() if provider.local else nullcontext():
            generated = provider.generate(
                SYSTEM,
                build_user_message(inquiry.question, given),
                num_predict=provider.num_predict,
                on_text=on_text,
                on_reasoning=on_reasoning,
            )
        return generated, digest

    def _check_support(self, answer: str, given: list[Excerpt]) -> list[dict[str, object]]:
        """Check each cited sentence against the excerpts it cites (support.py): its best
        similarity to a sentence of those excerpts, and how many of its words they contain."""
        vectors: dict[int, list[list[float]]] = {}  # excerpt number -> sentence vectors
        results: list[dict[str, object]] = []
        try:
            for claim in claims(answer):
                cited = [n for n in claim.labels if 1 <= n <= len(given)]
                if not cited:
                    continue
                claim_vector = self._embeddings.embed(claim.text).vector
                for n in cited:
                    if n not in vectors:
                        vectors[n] = [
                            self._embeddings.embed(s).vector
                            for s in passage_sentences(given[n - 1].text)
                        ]
                score = max(cosine(claim_vector, v) for n in cited for v in vectors[n])
                words = lexical_coverage(claim.text, " ".join(given[n - 1].text for n in cited))
                # Names and numbers (R10): compared with what the model saw of each excerpt,
                # its provenance line included (a publication date is evidence too).
                cited_text = " ".join(_as_given(given[n - 1]) for n in cited)
                others = " ".join(
                    _as_given(e) for i, e in enumerate(given, start=1) if i not in cited
                )
                elsewhere = names_elsewhere(claim.text, cited_text, others)
                numbers = missing_numbers(claim.text, cited_text)
                close = score >= self._settings.support_min_score or words >= LEXICAL_MIN
                results.append(
                    {
                        "start": claim.start,
                        "end": claim.end,
                        "labels": cited,
                        "score": round(score, 4),
                        "lexical": round(words, 4),
                        "names_elsewhere": elsewhere,
                        "numbers_missing": numbers,
                        "supported": close and not elsewhere and not numbers,
                    }
                )
        except ModelError as error:
            raise _job_error(error) from error
        return results

    @staticmethod
    def _set_status(inquiry: Inquiry, status: InquiryStatus) -> None:
        inquiry.status = status.value
        inquiry.updated_at = utcnow()

    def _finish(
        self,
        inquiry: Inquiry,
        status: InquiryStatus,
        started: float,
        *,
        reason: InsufficientReason | None = None,
    ) -> None:
        inquiry.status = status.value
        inquiry.insufficient_reason = reason.value if reason else None
        inquiry.error_code = None
        inquiry.error_detail = None
        inquiry.duration_ms = round((self._clock() - started) * 1000)
        inquiry.finished_at = utcnow()
        inquiry.updated_at = inquiry.finished_at

    @staticmethod
    def _store_excerpts(
        session: Session,
        inquiry: Inquiry,
        excerpts: list[Excerpt],
        *,
        given: int,
        cited: frozenset[int],
    ) -> None:
        session.execute(delete(InquiryExcerpt).where(InquiryExcerpt.inquiry_id == inquiry.id))
        for rank, excerpt in enumerate(excerpts, start=1):
            session.add(
                InquiryExcerpt(
                    inquiry_id=inquiry.id,
                    rank=rank,
                    chunk_id=excerpt.chunk_id,
                    document_id=excerpt.document_id,
                    source_id=excerpt.source_id,
                    score=excerpt.score,
                    in_prompt=rank <= given,
                    cited=rank in cited,
                    char_start=excerpt.char_start,
                    char_end=excerpt.char_end,
                    page=excerpt.page,
                    text=excerpt.text,
                )
            )
        session.flush()

    @staticmethod
    def _mark_cited(session: Session, inquiry: Inquiry, cited: frozenset[int]) -> None:
        for row in session.query(InquiryExcerpt).filter(InquiryExcerpt.inquiry_id == inquiry.id):
            row.cited = row.rank in cited
