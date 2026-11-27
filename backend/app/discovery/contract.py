"""The adapter contract every discovery provider implements (OSINT_DESIGN.md §4).

Provider-specific code lives in `app/discovery/providers/` and does not leak into case,
source, or RAG services.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.ingestion.collect import Collected
from app.jobs.queue import JobError
from app.sources.models import Source


class ProviderError(JobError):
    """A provider call failed. Codes (OSINT_DESIGN.md §4):

    - `provider_timeout`, `provider_unavailable`, `provider_rate_limited`: transient.
    - `provider_query_rejected`: the provider refused the query; `detail` is shown.
    - `provider_response_invalid`: malformed, unexpected, or oversized answer.
    - `entity_not_found`: the item no longer exists at the provider.
    - fetch policy codes (`blocked_by_robots`, `http_404`, ...) pass through unchanged.
    """

    def __init__(
        self,
        code: str,
        detail: str = "",
        *,
        transient: bool = False,
        retry_after: timedelta | None = None,
        sent: bool = True,
    ) -> None:
        super().__init__(code, detail, transient=transient, retry_after=retry_after)
        # False when Korpus did not send the request (its own limiter held it back), so a
        # background job can wait without counting an attempt.
        self.sent = sent


# Fetch errors that mean "try again later", and the provider code they become.
_TRANSIENT = {
    "timeout": "provider_timeout",
    "connection_error": "provider_unavailable",
    "robots_unavailable": "provider_unavailable",
    "http_429": "provider_rate_limited",
    "http_503": "provider_rate_limited",
}


def from_fetch_error(error: JobError, label: str) -> ProviderError:
    """The provider-level error for a failed HTTP call to provider `label`."""
    if error.code in _TRANSIENT:
        code = _TRANSIENT[error.code]
        detail = {
            "provider_timeout": f"{label} did not answer in time.",
            "provider_unavailable": f"{label} could not be reached.",
            "provider_rate_limited": f"{label} asked Korpus to slow down.",
        }[code]
        return ProviderError(code, detail, transient=True, retry_after=error.retry_after)
    if error.code.startswith("http_5"):
        return ProviderError("provider_unavailable", f"{label} had a server error.", transient=True)
    return ProviderError(error.code, error.detail, transient=error.transient)


@dataclass(frozen=True)
class DiscoveredItem:
    """One candidate as the provider returned it; nothing is added that was not there."""

    external_id: str
    url: str  # canonical URL; the source's `canonical_url` when the item is added
    title: str | None
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceFields:
    """How an added item is recorded as a source."""

    source_type: str
    retrieval_method: str
    source_name: str


class DiscoveryAdapter(Protocol):
    name: str  # "wikidata"
    version: str  # "0.1"; stored as `adapter = "wikidata/0.1"`
    label: str  # shown to the user: "Wikidata"
    retrieval_method: str  # sources it collects, e.g. "wikidata_api"
    sends_to: str  # host that receives the query text, shown in the UI notice

    @property
    def adapter(self) -> str: ...

    def search(self, query: str, params: Mapping[str, Any]) -> list[DiscoveredItem]:
        """Runs one query. Raises ProviderError."""
        ...

    def cooling_down_for(self) -> float:
        """Seconds until the provider may be asked again; 0 when it can be asked now."""
        ...

    def source_fields(self, item: DiscoveredItem) -> SourceFields: ...

    def collect(self, session: Session, source: Source) -> Collected:
        """Collects an added item's content for the `fetch_source` job. Raises ProviderError."""
        ...


def retry_after_seconds(retry_after: timedelta | None, default: float, cap: float) -> float:
    if retry_after is None:
        return default
    return min(max(retry_after.total_seconds(), 0.0), cap)
