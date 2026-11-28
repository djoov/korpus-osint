"""Request and response schemas for discovery (OSINT_DESIGN.md §4, §9)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.discovery.providers.rdap import InvalidTarget, parse_target

SearchStatusValue = Literal["queued", "running", "succeeded", "failed"]
ProviderValue = Literal["wikidata", "rdap", "gdelt"]


class WikidataParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Literal["id", "en"] = Field(
        default="id", description="Language of the search and of the rendered labels."
    )


class GdeltParams(BaseModel):
    """GDELT DOC API filters (OSINT_DESIGN.md §5). Ranges are in days only."""

    model_config = ConfigDict(extra="forbid")

    timespan: Literal["1d", "3d", "7d", "14d", "30d"] = "7d"
    language: Literal["any", "indonesian", "english"] = "any"
    country: Literal[
        "any", "indonesia", "malaysia", "singapore", "australia", "unitedstates", "unitedkingdom"
    ] = "any"
    max_records: int = Field(default=50, ge=10, le=250)
    sort: Literal["date", "relevance"] = "date"


class RdapParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _clean(value: str) -> str:
    value = " ".join(value.split())
    if len(value) < 2:
        raise ValueError("query must have at least 2 characters")
    if any(ord(ch) < 32 for ch in value):
        raise ValueError("query must not contain control characters")
    return value


class WikidataSearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["wikidata"]
    query: str = Field(min_length=1, max_length=300)
    params: WikidataParams = Field(default_factory=WikidataParams)

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        return _clean(value)


class RdapSearchIn(BaseModel):
    """A domain name, a public IP address, or a URL whose host is looked up."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["rdap"]
    query: str = Field(min_length=1, max_length=300)
    params: RdapParams = Field(default_factory=RdapParams)

    @field_validator("query")
    @classmethod
    def _valid_target(cls, value: str) -> str:
        value = _clean(value)
        try:
            parse_target(value)  # refused before anything is sent (OSINT_DESIGN.md §13)
        except InvalidTarget as exc:
            raise ValueError(str(exc)) from exc
        return value


class GdeltSearchIn(BaseModel):
    """English keywords: GDELT matches its English translations of each article."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["gdelt"]
    query: str = Field(min_length=1, max_length=300)
    params: GdeltParams = Field(default_factory=GdeltParams)

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        return _clean(value)


DiscoverySearchIn = Annotated[
    WikidataSearchIn | RdapSearchIn | GdeltSearchIn, Field(discriminator="provider")
]


class DiscoveryResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    rank: int
    external_id: str = Field(description="The provider's identifier, e.g. a Wikidata Q-ID.")
    url: str
    title: str | None
    details: dict[str, Any] = Field(description="Only fields the provider returned.")
    source_id: uuid.UUID | None = Field(
        description="The case's source for this result's URL, if it is already a source."
    )


class SearchAttempt(BaseModel):
    """One try of a background search (GDELT)."""

    attempt: int = Field(description="Which try this was; a held-back try keeps its number.")
    started_at: datetime
    finished_at: datetime | None = None
    outcome: Literal["running", "answered", "held", "failed"] = Field(
        description="running: the provider is being asked now; answered; held: Korpus did not "
        "send it because the provider is paused after a refusal (not counted as a try); failed."
    )
    code: str | None = Field(default=None, description="Error code of a held or failed try.")
    result_count: int | None = None
    retry_at: datetime | None = Field(default=None, description="When a failed try is repeated.")
    until: datetime | None = Field(default=None, description="When a held try is sent again.")


class DiscoverySearchSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    provider: ProviderValue
    adapter: str
    query: str
    params: dict[str, Any]
    status: SearchStatusValue
    error_code: str | None
    error_detail: str | None
    result_count: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # Searches that run as background jobs (GDELT): tries so far and the next one.
    attempts: int | None = None
    max_attempts: int | None = None
    next_attempt_at: datetime | None = Field(
        default=None, description="When a waiting search is tried next; null otherwise."
    )
    attempt_log: list[SearchAttempt] = Field(
        default_factory=list, description="Background searches: every try so far, oldest first."
    )


class DiscoverySearchDetail(DiscoverySearchSummary):
    results: list[DiscoveryResultRead]


class DiscoverySearchList(BaseModel):
    items: list[DiscoverySearchSummary]
    total: int
    limit: int
    offset: int


class ProviderRead(BaseModel):
    name: ProviderValue
    label: str
    adapter: str
    sends_to: str = Field(description="Host that receives the query text.")
    cooling_down_s: float = Field(
        description="Seconds until the provider may be asked again after it asked Korpus "
        "to slow down; 0 when it can be asked now."
    )
    searches: int = Field(description="Searches sent to this provider, in all cases.")
    last_success_at: datetime | None = Field(description="Last search that succeeded.")
    last_failure_at: datetime | None = Field(description="Last search that failed.")
    last_error_code: str | None = Field(description="Error code of the last failed search.")


class ProviderList(BaseModel):
    items: list[ProviderRead]
