"""HTTP endpoints for cases. Sync handlers run in FastAPI's threadpool."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.errors import ERROR_RESPONSES
from app.cases import service
from app.cases.schemas import CaseCreate, CaseList, CaseRead, CaseStatusFilter, CaseUpdate
from app.db.session import get_session

router = APIRouter(prefix="/cases", tags=["cases"], responses=ERROR_RESPONSES)

SessionDep = Annotated[Session, Depends(get_session)]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=CaseRead)
def create_case(data: CaseCreate, session: SessionDep) -> CaseRead:
    return CaseRead.model_validate(service.create_case(session, data))


@router.get("", response_model=CaseList)
def list_cases(
    session: SessionDep,
    status: CaseStatusFilter = "active",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CaseList:
    items, total = service.list_cases(session, status, limit, offset)
    return CaseList(
        items=[CaseRead.model_validate(c) for c in items], total=total, limit=limit, offset=offset
    )


@router.get("/{case_id}", response_model=CaseRead)
def get_case(case_id: uuid.UUID, session: SessionDep) -> CaseRead:
    return CaseRead.model_validate(service.get_case(session, case_id))


@router.patch("/{case_id}", response_model=CaseRead)
def update_case(case_id: uuid.UUID, data: CaseUpdate, session: SessionDep) -> CaseRead:
    return CaseRead.model_validate(service.update_case(session, case_id, data))


@router.post("/{case_id}/archive", response_model=CaseRead)
def archive_case(case_id: uuid.UUID, session: SessionDep) -> CaseRead:
    return CaseRead.model_validate(service.archive_case(session, case_id))


@router.post("/{case_id}/reopen", response_model=CaseRead)
def reopen_case(case_id: uuid.UUID, session: SessionDep) -> CaseRead:
    return CaseRead.model_validate(service.reopen_case(session, case_id))
