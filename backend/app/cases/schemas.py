"""Request and response schemas for the case API."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.cases.models import TITLE_MAX

TEXT_MAX = 10_000

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=TEXT_MAX)]

CaseStatusValue = Literal["active", "archived"]
CaseStatusFilter = Literal["active", "archived", "all"]


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("description", "objective", "scope", check_fields=False)
    @classmethod
    def _blank_to_none(cls, value: str | None) -> str | None:
        return value or None


class CaseCreate(_Input):
    title: Title
    description: LongText | None = None
    objective: LongText | None = None
    scope: LongText | None = None


class CaseUpdate(_Input):
    """Partial update. Omitted fields stay unchanged; `null` clears an optional field."""

    title: Title | None = None
    description: LongText | None = None
    objective: LongText | None = None
    scope: LongText | None = None

    @field_validator("title")
    @classmethod
    def _title_not_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("title cannot be null")
        return value


class CaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    description: str | None
    objective: str | None
    scope: str | None
    status: CaseStatusValue
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class CaseList(BaseModel):
    items: list[CaseRead]
    total: int = Field(description="Number of cases matching the filter, ignoring paging.")
    limit: int
    offset: int
