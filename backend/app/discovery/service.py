"""Discovery operations: run a search, list and read searches, add a result to the case.

Logs record identifiers, status, timing, and counts, never the query text: queries carry
the names under investigation (OSINT_DESIGN.md §10). The query is stored locally.
"""

import logging
import time
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.cases.service import CaseArchived, get_case
from app.core.errors import ApiError
from app.db.base import utcnow
from app.discovery.contract import DiscoveredItem
from app.discovery.models import DiscoveryResult, DiscoverySearch, SearchStatus
from app.discovery.registry import ProviderRegistry
from app.discovery.schemas import (
    DiscoveryResultRead,
    DiscoverySearchDetail,
    DiscoverySearchIn,
    DiscoverySearchSummary,
)
from app.jobs import queue
from app.jobs.models import JobKind
from app.jobs.queue import JobError
from app.sources.models import Source, SourceStatus

logger = logging.getLogger("korpus.discovery")


class SearchNotFound(ApiError):
    status_code = 404
    code = "discovery_search_not_found"
    message = "Discovery search not found."


class ResultNotFound(ApiError):
    status_code = 404
    code = "discovery_result_not_found"
    message = "Discovery result not found."


def _log(search: DiscoverySearch, started: float) -> None:
    logger.info(
        "discovery search finished",
        extra={
            "provider": search.provider,
            "case_id": str(search.case_id),
            "search_id": str(search.id),
            "status": search.status,
            "result_count": search.result_count,
            "error_code": search.error_code,
            "duration_ms": round((time.monotonic() - started) * 1000),
        },
    )


def _fail(session: Session, search: DiscoverySearch, code: str, detail: str | None) -> None:
    search.status = SearchStatus.FAILED.value
    search.error_code = code
    search.error_detail = detail or None
    search.finished_at = utcnow()
    session.commit()


def run_search(
    session: Session, registry: ProviderRegistry, case_id: uuid.UUID, data: DiscoverySearchIn
) -> DiscoverySearch:
    """Runs a quick lookup inside the request and stores it with its results.

    A provider failure is recorded on the search (status `failed`) and returned; it does
    not affect the rest of the case (OSINT_DESIGN.md §4, failure isolation).
    """
    case = get_case(session, case_id)
    if case.is_archived:
        raise CaseArchived()
    adapter = registry.get(data.provider)
    params = data.params.model_dump()
    now = utcnow()
    search = DiscoverySearch(
        case_id=case_id,
        provider=adapter.name,
        adapter=adapter.adapter,
        query=data.query,
        params=params,
        status=SearchStatus.RUNNING.value,
        created_at=now,
        started_at=now,
    )
    session.add(search)
    session.commit()  # the attempt is in the collection log even if the call never returns

    started = time.monotonic()
    try:
        items = adapter.search(data.query, params)
    except JobError as error:  # ProviderError, or a fetch policy error
        _fail(session, search, error.code, error.detail)
        _log(search, started)
        return search
    except Exception:
        _fail(session, search, "internal_error", "Korpus failed while reading the answer.")
        _log(search, started)
        raise

    seen: set[str] = set()
    unique: list[DiscoveredItem] = []
    for item in items:
        if item.external_id not in seen:
            seen.add(item.external_id)
            unique.append(item)
    for rank, item in enumerate(unique, start=1):
        session.add(
            DiscoveryResult(
                search_id=search.id,
                case_id=case_id,
                rank=rank,
                external_id=item.external_id,
                url=item.url,
                title=item.title,
                details=dict(item.details),
            )
        )
    search.status = SearchStatus.SUCCEEDED.value
    search.result_count = len(unique)
    search.finished_at = utcnow()
    session.commit()
    _log(search, started)
    return search


def list_searches(
    session: Session,
    case_id: uuid.UUID,
    provider: str | None,
    limit: int,
    offset: int,
) -> tuple[list[DiscoverySearchSummary], int]:
    get_case(session, case_id)  # 404 for unknown cases
    query = select(DiscoverySearch).where(DiscoverySearch.case_id == case_id)
    if provider:
        query = query.where(DiscoverySearch.provider == provider)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = session.scalars(
        query.order_by(DiscoverySearch.created_at.desc(), DiscoverySearch.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return [DiscoverySearchSummary.model_validate(r) for r in rows], total


def get_search_detail(session: Session, search_id: uuid.UUID) -> DiscoverySearchDetail:
    search = session.get(DiscoverySearch, search_id)
    if search is None:
        raise SearchNotFound()
    results = session.scalars(
        select(DiscoveryResult)
        .where(DiscoveryResult.search_id == search_id)
        .order_by(DiscoveryResult.rank)
    ).all()
    urls = [r.url for r in results]
    in_case: dict[str, uuid.UUID] = {}
    if urls:
        in_case = {
            url: sid
            for url, sid in session.execute(
                select(Source.canonical_url, Source.id).where(
                    Source.case_id == search.case_id, Source.canonical_url.in_(urls)
                )
            )
            if url is not None
        }
    return DiscoverySearchDetail(
        **DiscoverySearchSummary.model_validate(search).model_dump(),
        results=[
            DiscoveryResultRead(
                id=r.id,
                rank=r.rank,
                external_id=r.external_id,
                url=r.url,
                title=r.title,
                details=r.details or {},
                source_id=in_case.get(r.url),
            )
            for r in results
        ],
    )


def _existing(session: Session, case_id: uuid.UUID, url: str) -> Source | None:
    return session.scalars(
        select(Source).where(Source.case_id == case_id, Source.canonical_url == url)
    ).first()


def add_result(
    session: Session, registry: ProviderRegistry, result_id: uuid.UUID
) -> tuple[Source, bool]:
    """Makes a result a source of its case and queues its collection.

    Returns (source, duplicate). A result whose URL is already a source of the case
    returns that source.
    """
    result = session.get(DiscoveryResult, result_id)
    if result is None:
        raise ResultNotFound()
    search = session.get(DiscoverySearch, result.search_id)
    if search is None:  # cannot happen with the foreign key; keeps the types honest
        raise ResultNotFound()
    if get_case(session, result.case_id).is_archived:
        raise CaseArchived()
    adapter = registry.get(search.provider)
    existing = _existing(session, result.case_id, result.url)
    if existing is not None:
        return existing, True

    fields = adapter.source_fields(
        DiscoveredItem(
            external_id=result.external_id,
            url=result.url,
            title=result.title,
            details=result.details or {},
        )
    )
    source = Source(
        case_id=result.case_id,
        source_type=fields.source_type,
        retrieval_method=fields.retrieval_method,
        adapter=adapter.adapter,
        submitted_url=result.url,
        canonical_url=result.url,
        title=result.title,
        source_name=fields.source_name,
        status=SourceStatus.PENDING.value,
        discovery_result_id=result.id,
    )
    session.add(source)
    try:
        session.flush()
    except IntegrityError:  # added by another request just now
        session.rollback()
        existing = _existing(session, result.case_id, result.url)
        if existing is None:
            raise
        return existing, True
    queue.enqueue(session, JobKind.FETCH_SOURCE, case_id=source.case_id, source_id=source.id)
    session.commit()
    logger.info(
        "discovery result added",
        extra={
            "provider": search.provider,
            "case_id": str(source.case_id),
            "search_id": str(search.id),
            "source_id": str(source.id),
        },
    )
    return source, False


def provider_stats(session: Session) -> dict[str, dict[str, object]]:
    """Per provider, from the collection log: searches, last success, last failure."""
    stats: dict[str, dict[str, object]] = {}
    rows = session.execute(
        select(
            DiscoverySearch.provider, func.count(), func.max(DiscoverySearch.finished_at)
        ).group_by(DiscoverySearch.provider)
    ).all()
    for provider, count, _ in rows:
        stats[provider] = {"searches": count}
    for status_value, key in (
        (SearchStatus.SUCCEEDED, "success"),
        (SearchStatus.FAILED, "failure"),
    ):
        latest = session.execute(
            select(DiscoverySearch.provider, func.max(DiscoverySearch.finished_at))
            .where(DiscoverySearch.status == status_value.value)
            .group_by(DiscoverySearch.provider)
        ).all()
        for provider, at in latest:
            stats.setdefault(provider, {"searches": 0})[f"last_{key}_at"] = at
    for provider, entry in stats.items():
        if entry.get("last_failure_at") is not None:
            entry["last_error_code"] = session.scalar(
                select(DiscoverySearch.error_code)
                .where(
                    DiscoverySearch.provider == provider,
                    DiscoverySearch.status == SearchStatus.FAILED.value,
                )
                .order_by(DiscoverySearch.finished_at.desc())
                .limit(1)
            )
    return stats
