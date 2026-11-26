"""Endpoints for investigation chat: ask a case-scoped question, read the answer
(RAG_DESIGN.md §13)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.errors import ERROR_RESPONSES
from app.cases.service import CaseArchived, get_case
from app.core.errors import ApiError
from app.db.session import get_session
from app.jobs import queue
from app.jobs.models import JobKind
from app.rag.models import Inquiry, InquiryExcerpt, InquiryStatus
from app.rag.progress import AnswerProgress
from app.sources.models import Document, Source

router = APIRouter(tags=["inquiries"], responses=ERROR_RESPONSES)

SessionDep = Annotated[Session, Depends(get_session)]

InsufficientReasonValue = Literal[
    "no_indexed_sources",
    "below_score_floor",
    "model_declined",
    "no_valid_citation",
    "unsupported_citations",
]
InquiryStatusValue = Literal[
    "queued", "retrieving", "generating", "answered", "insufficient_evidence", "failed"
]


class InquiryNotFound(ApiError):
    status_code = 404
    code = "inquiry_not_found"
    message = "Question not found."


class QuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=1000)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("The question is empty.")
        return value


class ExcerptRead(BaseModel):
    """One retrieved passage. `label` is how the answer cites it, e.g. "S2"."""

    label: str
    rank: int
    score: float
    in_prompt: bool
    cited: bool
    chunk_id: uuid.UUID | None
    document_id: uuid.UUID
    source_id: uuid.UUID
    source_title: str | None
    source_name: str | None
    source_url: str | None
    original_filename: str | None
    captured_at: datetime
    page: int | None
    char_start: int
    char_end: int
    text: str


class CitationCheck(BaseModel):
    start: int
    end: int
    labels: list[int]
    score: float  # best similarity to a sentence of the cited passages
    lexical: float | None = None  # share of the sentence's words found in them
    # R10 (THREAT_MODEL.md): names that occur only in another excerpt given to the model,
    # and numbers the cited passages do not contain. Either makes the sentence unsupported.
    names_elsewhere: list[str] = Field(default_factory=list)
    numbers_missing: list[str] = Field(default_factory=list)
    supported: bool


class ProgressStep(BaseModel):
    key: Literal["search", "read", "think", "write", "check"] = Field(
        description="search: embedding the question and searching the case; read: the model "
        "loads and reads the excerpts (until its first token); think: a reasoning model "
        "thinks before answering; write: the model writes; check: citations and "
        "statements are checked. `read` repeats when a provider fails and the next takes over."
    )
    running: bool
    elapsed_ms: int
    counts: dict[str, float] = Field(
        description="search: passages, sources, best; read: passages; write: tokens (about "
        "one per streamed part); check: citations, statements, supported."
    )


class ModelInUse(BaseModel):
    provider: str
    label: str
    model: str
    local: bool


class FailedProvider(BaseModel):
    provider: str
    label: str
    code: str


class AnswerProgressRead(BaseModel):
    steps: list[ProgressStep]
    draft: str | None = Field(
        description="The model's text so far, before any check. Not an answer; replaced by "
        "the checked answer when the job ends."
    )
    reasoning: str | None = Field(
        default=None, description="A reasoning model's thinking so far, when it returns it."
    )
    model: ModelInUse | None = Field(default=None, description="The model working on it now.")
    failed: list[FailedProvider] = Field(
        default_factory=list, description="Providers that failed on this question."
    )


class FailedAttemptRead(BaseModel):
    provider: str
    model: str
    error: str


class InquirySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    question: str
    status: InquiryStatusValue
    insufficient_reason: InsufficientReasonValue | None
    created_at: datetime
    finished_at: datetime | None


class InquiryRead(InquirySummary):
    answer: str | None
    uncited_output: str | None
    answer_truncated: bool
    dropped_citations: int
    citation_checks: list[CitationCheck] | None = Field(
        description="One entry per cited sentence: its offsets in `answer` (or "
        "`uncited_output`), the excerpt numbers, similarity, and whether it is supported."
    )
    unsupported_citations: int
    mixed_digests: bool
    llm_provider: str | None = Field(
        description="`ollama` (local) or the cloud provider that answered, e.g. `groq`."
    )
    llm_model: str | None
    llm_model_digest: str | None
    llm_attempts: list[FailedAttemptRead] | None = Field(
        description="Providers that failed before the one that answered."
    )
    reasoning: str | None = Field(
        description="The model's thinking before the answer, when it returned it."
    )
    embedding_model: str | None
    prompt_version: str | None
    retrieval_params: dict[str, Any] | None
    prompt_tokens: int | None
    output_tokens: int | None
    duration_ms: int | None
    error_code: str | None
    error_detail: str | None
    excerpts: list[ExcerptRead]
    progress: AnswerProgressRead | None = Field(
        default=None, description="What the answer job is doing; only while it is pending."
    )


class InquiryList(BaseModel):
    items: list[InquirySummary]
    total: int
    limit: int
    offset: int


_PENDING = {
    InquiryStatus.QUEUED.value,
    InquiryStatus.RETRIEVING.value,
    InquiryStatus.GENERATING.value,
}


def _progress(request: Request, inquiry: Inquiry) -> AnswerProgressRead | None:
    registry: AnswerProgress | None = getattr(request.app.state, "answer_progress", None)
    if registry is None or inquiry.status not in _PENDING:
        return None
    snapshot = registry.get(inquiry.id)
    if snapshot is None:
        return None
    return AnswerProgressRead(
        steps=[
            ProgressStep(key=s.key, running=s.running, elapsed_ms=s.elapsed_ms, counts=s.counts)
            for s in snapshot.steps
        ],
        draft=snapshot.draft,
        reasoning=snapshot.reasoning,
        model=ModelInUse(**vars(snapshot.model)) if snapshot.model else None,
        failed=[FailedProvider(**vars(f)) for f in snapshot.failed],
    )


def _read(session: Session, inquiry: Inquiry) -> InquiryRead:
    rows = session.execute(
        select(InquiryExcerpt, Source, Document.captured_at)
        .join(Source, Source.id == InquiryExcerpt.source_id)
        .join(Document, Document.id == InquiryExcerpt.document_id)
        .where(InquiryExcerpt.inquiry_id == inquiry.id)
        .order_by(InquiryExcerpt.rank)
    ).all()
    excerpts = [
        ExcerptRead(
            label=f"S{e.rank}",
            rank=e.rank,
            score=e.score,
            in_prompt=e.in_prompt,
            cited=e.cited,
            chunk_id=e.chunk_id,
            document_id=e.document_id,
            source_id=e.source_id,
            source_title=s.title,
            source_name=s.source_name,
            source_url=s.submitted_url,
            original_filename=s.original_filename,
            captured_at=captured_at,
            page=e.page,
            char_start=e.char_start,
            char_end=e.char_end,
            text=e.text,
        )
        for e, s, captured_at in rows
    ]
    summary = InquirySummary.model_validate(inquiry)
    return InquiryRead(
        **summary.model_dump(),
        **{
            name: getattr(inquiry, name)
            for name in InquiryRead.model_fields
            if name not in InquirySummary.model_fields and name not in {"excerpts", "progress"}
        },
        excerpts=excerpts,
    )


@router.post("/cases/{case_id}/inquiries", response_model=InquiryRead, status_code=202)
def ask(case_id: uuid.UUID, data: QuestionIn, session: SessionDep) -> InquiryRead:
    """Ask a question about the case. The answer is prepared in the background; poll
    `GET /api/inquiries/{id}` until the status is final."""
    case = get_case(session, case_id)
    if case.is_archived:
        raise CaseArchived()
    inquiry = Inquiry(case_id=case_id, question=data.question)
    session.add(inquiry)
    session.flush()
    queue.enqueue(session, JobKind.ANSWER_INQUIRY, case_id=case_id, inquiry_id=inquiry.id)
    session.commit()
    return _read(session, inquiry)


@router.get("/inquiries/{inquiry_id}", response_model=InquiryRead)
def get_inquiry(inquiry_id: uuid.UUID, session: SessionDep, request: Request) -> InquiryRead:
    """The question and its answer; while it is being answered, also `progress`."""
    inquiry = session.get(Inquiry, inquiry_id)
    if inquiry is None:
        raise InquiryNotFound()
    read = _read(session, inquiry)
    read.progress = _progress(request, inquiry)
    return read


@router.get("/cases/{case_id}/inquiries", response_model=InquiryList)
def list_inquiries(
    case_id: uuid.UUID,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> InquiryList:
    """The case's questions, newest first."""
    get_case(session, case_id)
    where = Inquiry.case_id == case_id
    total = session.scalar(select(func.count()).select_from(Inquiry).where(where)) or 0
    items = session.scalars(
        select(Inquiry)
        .where(where)
        .order_by(Inquiry.created_at.desc(), Inquiry.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return InquiryList(
        items=[InquirySummary.model_validate(i) for i in items],
        total=total,
        limit=limit,
        offset=offset,
    )
