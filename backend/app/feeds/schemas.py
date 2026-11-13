"""Request and response schemas for feeds."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.sources.schemas import JobRead


class FeedRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    submitted_url: str
    canonical_url: str
    final_url: str | None
    title: str | None
    site_url: str | None
    status: Literal["active", "failed"]
    last_polled_at: datetime | None
    last_success_at: datetime | None
    last_new_items: int | None = Field(description="Sources the last successful poll added.")
    last_seen_items: int | None = Field(description="Entries in the feed at the last poll.")
    error_code: str | None
    error_detail: str | None
    created_at: datetime
    updated_at: datetime
    source_count: int = Field(description="Sources in the case that came from this feed.")
    latest_job: JobRead | None


class FeedList(BaseModel):
    items: list[FeedRead]
    total: int
    limit: int
    offset: int


class FeedUrlIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=4096)


class FeedSubmission(BaseModel):
    feed: FeedRead
    duplicate: bool = Field(description="True if the case already had this feed.")
