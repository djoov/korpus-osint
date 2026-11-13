"""Endpoints for RSS/Atom feeds."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.errors import ERROR_RESPONSES
from app.db.session import get_session
from app.feeds import service
from app.feeds.schemas import FeedList, FeedRead, FeedSubmission, FeedUrlIn

router = APIRouter(tags=["feeds"], responses=ERROR_RESPONSES)

SessionDep = Annotated[Session, Depends(get_session)]


@router.get("/cases/{case_id}/feeds", response_model=FeedList)
def list_feeds(
    case_id: uuid.UUID,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FeedList:
    items, total = service.list_feeds(session, case_id, limit, offset)
    return FeedList(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/cases/{case_id}/feeds",
    response_model=FeedSubmission,
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"model": FeedSubmission, "description": "The feed was already in the case."}},
)
def register_feed(
    case_id: uuid.UUID, data: FeedUrlIn, response: Response, session: SessionDep
) -> FeedSubmission:
    """Register an RSS or Atom feed and queue its first poll (202), or return the
    existing feed (200)."""
    feed, duplicate = service.register_feed(session, case_id, data.url)
    if duplicate:
        response.status_code = status.HTTP_200_OK
    return FeedSubmission(feed=service.get_feed(session, feed.id), duplicate=duplicate)


@router.get("/feeds/{feed_id}", response_model=FeedRead)
def get_feed(feed_id: uuid.UUID, session: SessionDep) -> FeedRead:
    return service.get_feed(session, feed_id)


@router.post("/feeds/{feed_id}/poll", response_model=FeedRead, status_code=202)
def poll_feed(feed_id: uuid.UUID, session: SessionDep) -> FeedRead:
    """Queue a poll now: the newest entries (at most 50) not yet in the case become sources."""
    service.poll_feed(session, feed_id)
    return service.get_feed(session, feed_id)
