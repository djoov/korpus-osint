"""Collectors: sources whose content comes from a provider API instead of a page fetch.

A Wikidata entity is collected by calling the Wikidata API, filtering the answer, and
rendering it as text (OSINT_DESIGN.md §6). The `fetch_source` job hands such sources to
the collector registered for their `retrieval_method`, then stores and indexes the result
like any other capture. Ingestion knows only this interface, not the providers.
"""

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import Session

from app.ingestion.extract import Extraction
from app.sources.models import Source


@dataclass(frozen=True)
class Collected:
    body: bytes  # stored as the capture: the provider's answer after filtering
    content_type: str
    extraction: Extraction  # the text that is indexed and cited
    final_url: str


class Collector(Protocol):
    def collect(self, session: Session, source: Source) -> Collected:
        """Raises JobError (transient for timeouts and rate limits) on failure."""
        ...
