"""GDELT news search, adapter `gdelt/0.1` (OSINT_DESIGN.md §1.1, §1.4, §5, §14).

- One request to the DOC 2.0 API (`mode=artlist`, `format=json`) per search, in a
  background job: GDELT answers in 12-25 s and refused most requests in the spike.
- Errors arrive as `200 text/html` with a one-line message; `{}` means no results; 429
  has no `Retry-After`. Korpus reads the message as text and never parses it as HTML.
- Matching runs on GDELT's English translations of each article, so the form asks for
  English keywords; language and country filters select the sources.
- Results are candidate articles. An added result becomes a `news_article` source that is
  fetched like any page (fetch policy, robots.txt, limits). `seendate` is when GDELT saw
  the article, not when it was published, and never fills `published_at`.
"""

import json
import logging
import re
import time
from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

from app.discovery.contract import (
    DiscoveredItem,
    ProviderError,
    SourceFields,
    from_fetch_error,
)
from app.discovery.limiter import ProviderLimiter
from app.ingestion.fetcher import JSON_TYPES, SafeFetcher, Timeouts
from app.ingestion.urls import UrlNotAllowed, canonicalize, validate_url
from app.jobs.queue import JobError
from app.sources.models import RetrievalMethod, SourceType

logger = logging.getLogger("korpus.discovery")

API = "https://api.gdeltproject.org/api/v2/doc/doc"
# GDELT's TLS handshake took about 10 s on 2026-11-27 (TCP 0.3 s, first byte 0.7 s);
# httpx counts the handshake as connecting.
TIMEOUTS = Timeouts(connect_s=30.0, read_s=60.0, total_s=90.0)
# Wait for a turn inside a job at most this long; longer waits put the job back.
JOB_MAX_WAIT_S = 60.0
# GDELT gives no Retry-After. After a 429 Korpus pauses this long before any request.
COOL_DOWN_S = 300.0
# A refused search is tried again after 5, 15, and 30 minutes (OSINT_DESIGN.md §2).
RETRY_SCHEDULE = (timedelta(minutes=5), timedelta(minutes=15), timedelta(minutes=30))
MAX_ATTEMPTS = len(RETRY_SCHEDULE) + 1
MAX_TITLE = 500

TIMESPANS = ("1d", "3d", "7d", "14d", "30d")
LANGUAGES = {"any": None, "indonesian": "indonesian", "english": "english"}
COUNTRIES = {
    "any": None,
    "indonesia": "indonesia",
    "malaysia": "malaysia",
    "singapore": "singapore",
    "australia": "australia",
    "unitedstates": "unitedstates",
    "unitedkingdom": "unitedkingdom",
}
SORTS = {"date": "datedesc", "relevance": "hybridrel"}
_TAGS = re.compile(r"<[^>]*>")
_SEEN = re.compile(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z")


def build_url(query: str, params: Mapping[str, Any]) -> str:
    """The DOC API request for a query and validated parameters (schemas.GdeltParams)."""
    terms = [query]
    language = LANGUAGES.get(params.get("language", "any"))
    country = COUNTRIES.get(params.get("country", "any"))
    if language:
        terms.append(f"sourcelang:{language}")
    if country:
        terms.append(f"sourcecountry:{country}")
    return (
        API
        + "?"
        + urlencode(
            {
                "query": " ".join(terms),
                "mode": "artlist",
                "format": "json",
                "maxrecords": str(int(params.get("max_records", 50))),
                "timespan": params.get("timespan", "7d"),
                "sort": SORTS[params.get("sort", "date")],
            }
        )
    )


def seen_at(raw: Any) -> str | None:
    """`20261124T063000Z` → `2026-11-24T06:30:00Z`."""
    match = _SEEN.fullmatch(raw) if isinstance(raw, str) else None
    if match is None:
        return None
    y, mo, d, h, mi, s = match.groups()
    return f"{y}-{mo}-{d}T{h}:{mi}:{s}Z"


def parse_articles(data: Any) -> list[DiscoveredItem]:
    """Articles with a public http(s) URL, deduplicated by canonical URL, in GDELT's order."""
    if data is None or data == {}:
        return []  # GDELT's "no results"
    if not isinstance(data, dict) or not isinstance(data.get("articles", []), list):
        raise ProviderError("provider_response_invalid", "Unexpected answer from GDELT.")
    items: list[DiscoveredItem] = []
    seen: set[str] = set()
    for article in data.get("articles", []):
        if not isinstance(article, dict) or not isinstance(article.get("url"), str):
            continue
        url = article["url"].strip()
        try:
            validate_url(url)
            canonical = canonicalize(url)
        except (UrlNotAllowed, ValueError):
            continue  # not a URL Korpus would fetch
        if canonical in seen:
            continue
        seen.add(canonical)
        title = article.get("title")
        details: dict[str, Any] = {}
        for key in ("domain", "language", "sourcecountry"):
            value = article.get(key)
            if isinstance(value, str) and value.strip():
                details[key] = value.strip()[:100]
        seen_time = seen_at(article.get("seendate"))
        if seen_time:
            details["seen_by_gdelt"] = seen_time
        items.append(
            DiscoveredItem(
                external_id=canonical,
                url=canonical,
                title=" ".join(title.split())[:MAX_TITLE] if isinstance(title, str) else None,
                details=details,
            )
        )
    return items


class GdeltAdapter:
    name = "gdelt"
    version = "0.1"
    label = "GDELT"
    retrieval_method = RetrievalMethod.GDELT_API.value
    sends_to = "api.gdeltproject.org"
    background = True  # searches run as `discover_search` jobs
    max_attempts = MAX_ATTEMPTS
    collects = False  # added articles are fetched as pages, not by this adapter

    def __init__(self, fetcher: SafeFetcher, limiter: ProviderLimiter) -> None:
        self._fetcher = fetcher
        self._limiter = limiter

    @property
    def adapter(self) -> str:
        return f"{self.name}/{self.version}"

    def cooling_down_for(self) -> float:
        return self._limiter.cooling_down_for()

    def search(self, query: str, params: Mapping[str, Any]) -> list[DiscoveredItem]:
        url = build_url(query, params)
        started = time.monotonic()
        with self._limiter.slot(JOB_MAX_WAIT_S):
            try:
                result = self._fetcher.fetch(
                    url, purpose="api_text", accept="application/json", timeouts=TIMEOUTS
                )
            except JobError as error:
                provider_error = from_fetch_error(error, self.label)
                if provider_error.code == "provider_rate_limited":
                    self._limiter.cool_down(COOL_DOWN_S)
                logger.info(
                    "provider call failed",
                    extra={
                        "provider": self.name,
                        "error_code": provider_error.code,
                        "duration_ms": round((time.monotonic() - started) * 1000),
                    },
                )
                raise provider_error from error
        logger.info(
            "provider call completed",
            extra={
                "provider": self.name,
                "bytes": len(result.body),
                "duration_ms": round((time.monotonic() - started) * 1000),
            },
        )
        if result.content_type not in JSON_TYPES:
            # GDELT's error page, e.g. "Your query was too short or too long."
            message = " ".join(
                _TAGS.sub(" ", result.body[:2000].decode("utf-8", "replace")).split()
            )
            raise ProviderError(
                "provider_query_rejected", message[:300] or "GDELT refused the query."
            )
        try:
            data = json.loads(result.body) if result.body.strip() else None
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                "provider_response_invalid", "GDELT did not answer with JSON."
            ) from exc
        return parse_articles(data)

    def source_fields(self, item: DiscoveredItem) -> SourceFields:
        domain = item.details.get("domain")
        return SourceFields(
            source_type=SourceType.NEWS_ARTICLE.value,
            retrieval_method=self.retrieval_method,
            source_name=domain if isinstance(domain, str) else "",
        )
