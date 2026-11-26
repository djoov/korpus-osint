"""Response schemas for sources, documents, and their jobs."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SourceTypeValue = Literal[
    "web_page", "rss_item", "news_article", "upload", "wikidata_entity", "rdap_record"
]
RetrievalMethodValue = Literal[
    "manual_url", "rss_feed", "gdelt_api", "upload", "wikidata_api", "rdap"
]
SourceStatusValue = Literal["pending", "fetching", "captured", "failed"]
ParseStatusValue = Literal["pending", "parsed", "empty", "failed"]
IndexStatusValue = Literal["not_indexed", "indexing", "indexed", "failed"]


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    document_id: uuid.UUID | None = None  # the capture a parse or index job works on
    status: Literal["queued", "running", "succeeded", "failed"]
    attempts: int
    max_attempts: int
    next_attempt_at: datetime
    error_code: str | None
    error_detail: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class IndexProgressRead(BaseModel):
    done: int
    total: int


class DocumentRead(BaseModel):
    """One captured copy. The text itself is served by GET /api/documents/{id}/text."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_id: uuid.UUID
    captured_at: datetime
    http_status: int | None
    content_type: str
    byte_size: int
    content_sha256: str
    parse_status: ParseStatusValue
    parser: str | None
    parse_error: str | None
    text_char_count: int | None
    text_sha256: str | None
    language: str | None
    page_count: int | None
    index_status: IndexStatusValue
    index_error: str | None = Field(
        description="`code: detail` of the last indexing failure, or `same_text: <document id>` "
        "when an earlier capture with the same text is indexed instead."
    )
    chunk_count: int
    chunker: str | None = Field(
        default=None, description="How the text was split, e.g. `paragraph/1 target=1600 …`."
    )
    embedding_model: str | None = Field(default=None, description="Model of the chunk vectors.")
    index_progress: IndexProgressRead | None = Field(
        description="Chunks embedded so far while an indexing job runs."
    )
    blob_available: bool
    created_at: datetime


class _SourceBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    source_type: SourceTypeValue
    retrieval_method: RetrievalMethodValue
    title: str | None
    source_name: str | None
    submitted_url: str | None
    original_filename: str | None
    feed_id: uuid.UUID | None
    status: SourceStatusValue
    error_code: str | None
    published_at: datetime | None
    first_collected_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SourceSummary(_SourceBase):
    latest_parse_status: ParseStatusValue | None
    index_status: IndexStatusValue = Field(
        description="`indexed` if any capture is indexed, else `indexing` or `failed` if one "
        "is, else `not_indexed`."
    )
    document_count: int


class SourceList(BaseModel):
    items: list[SourceSummary]
    total: int
    limit: int
    offset: int


class FoundVia(BaseModel):
    """The discovery search a source was added from (OSINT_DESIGN.md §9)."""

    search_id: uuid.UUID
    provider: str
    adapter: str
    query: str
    searched_at: datetime
    rank: int = Field(description="Position of the result in the provider's answer, from 1.")
    external_id: str


class SourceDetail(_SourceBase):
    adapter: str | None
    canonical_url: str | None
    final_url: str | None
    author: str | None
    published_at_raw: str | None
    error_detail: str | None
    last_attempt_at: datetime | None
    found_via: FoundVia | None = None
    documents: list[DocumentRead]
    latest_job: JobRead | None
    jobs: list[JobRead] = Field(
        default_factory=list,
        description="The source's jobs, oldest first (collect, parse, index): with their "
        "timestamps they show each processing step and how long it took.",
    )


class SourceUrlIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=4096)


class SourceSubmission(BaseModel):
    source: SourceDetail
    duplicate: bool = Field(description="True if the case already had this URL or file.")


class DocumentText(BaseModel):
    document_id: uuid.UUID
    parse_status: ParseStatusValue
    char_count: int
    text: str | None
