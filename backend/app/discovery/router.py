"""Endpoints for OSINT discovery (OSINT_DESIGN.md)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.errors import ERROR_RESPONSES
from app.db.session import get_session
from app.discovery import service
from app.discovery.registry import ProviderRegistry
from app.discovery.schemas import (
    DiscoverySearchDetail,
    DiscoverySearchIn,
    DiscoverySearchList,
    ProviderList,
    ProviderRead,
    ProviderValue,
)
from app.sources import service as sources_service
from app.sources.router import BlobsDep
from app.sources.schemas import SourceSubmission

router = APIRouter(tags=["discovery"], responses=ERROR_RESPONSES)

SessionDep = Annotated[Session, Depends(get_session)]


def get_providers(request: Request) -> ProviderRegistry:
    return request.app.state.providers


ProvidersDep = Annotated[ProviderRegistry, Depends(get_providers)]


@router.get("/discovery/providers", response_model=ProviderList)
def list_providers(providers: ProvidersDep, session: SessionDep) -> ProviderList:
    """The providers Korpus can query, where each sends the query, whether it is cooling
    down after asking Korpus to slow down, and its record in the collection log."""
    stats = service.provider_stats(session)
    return ProviderList(
        items=[
            ProviderRead(
                name=a.name,  # type: ignore[arg-type]
                label=a.label,
                adapter=a.adapter,
                sends_to=a.sends_to,
                cooling_down_s=round(a.cooling_down_for(), 1),
                searches=int(stats.get(a.name, {}).get("searches", 0)),  # type: ignore[call-overload]
                last_success_at=stats.get(a.name, {}).get("last_success_at"),  # type: ignore[arg-type]
                last_failure_at=stats.get(a.name, {}).get("last_failure_at"),  # type: ignore[arg-type]
                last_error_code=stats.get(a.name, {}).get("last_error_code"),  # type: ignore[arg-type]
            )
            for a in providers.all()
        ]
    )


@router.post(
    "/cases/{case_id}/discovery/searches",
    response_model=DiscoverySearchDetail,
    status_code=status.HTTP_201_CREATED,
)
def run_search(
    case_id: uuid.UUID, data: DiscoverySearchIn, session: SessionDep, providers: ProvidersDep
) -> DiscoverySearchDetail:
    """Send one query to a provider and store it with its results (201).

    The query text leaves this computer: it is sent to the provider (`sends_to` in
    `GET /api/discovery/providers`). A provider failure is returned as a search with
    `status = failed` and its `error_code`; it is still recorded.
    """
    search = service.run_search(session, providers, case_id, data)
    return service.get_search_detail(session, search.id)


@router.get("/cases/{case_id}/discovery/searches", response_model=DiscoverySearchList)
def list_searches(
    case_id: uuid.UUID,
    session: SessionDep,
    provider: ProviderValue | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DiscoverySearchList:
    """The case's discovery searches, newest first: its collection log."""
    items, total = service.list_searches(session, case_id, provider, limit, offset)
    return DiscoverySearchList(items=items, total=total, limit=limit, offset=offset)


@router.get("/discovery/searches/{search_id}", response_model=DiscoverySearchDetail)
def get_search(search_id: uuid.UUID, session: SessionDep) -> DiscoverySearchDetail:
    return service.get_search_detail(session, search_id)


@router.post(
    "/discovery/results/{result_id}/add",
    response_model=SourceSubmission,
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"model": SourceSubmission, "description": "The result was already a source."}},
)
def add_result(
    result_id: uuid.UUID,
    response: Response,
    session: SessionDep,
    providers: ProvidersDep,
    blobs: BlobsDep,
) -> SourceSubmission:
    """Add a result to its case as a source and queue its collection (202), or return the
    existing source with the same URL (200)."""
    source, duplicate = service.add_result(session, providers, result_id)
    if duplicate:
        response.status_code = status.HTTP_200_OK
    detail = sources_service.get_source_detail(session, source.id, blobs)
    return SourceSubmission(source=detail, duplicate=duplicate)
