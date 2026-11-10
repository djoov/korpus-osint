"""Case use cases. Pure database logic; no HTTP concerns."""

import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.cases.models import CaseStatus, InvestigationCase
from app.cases.schemas import CaseCreate, CaseStatusFilter, CaseUpdate
from app.core.errors import ApiError
from app.db.base import utcnow

logger = logging.getLogger("korpus.cases")


class CaseNotFound(ApiError):
    status_code = 404
    code = "case_not_found"
    message = "Case not found."


class CaseArchived(ApiError):
    status_code = 409
    code = "case_archived"
    message = "Archived cases are read-only. Reopen the case to edit it."


def create_case(session: Session, data: CaseCreate) -> InvestigationCase:
    case = InvestigationCase(**data.model_dump())
    session.add(case)
    session.commit()
    # Log identifiers only: titles may contain personal data.
    logger.info("case created", extra={"case_id": str(case.id)})
    return case


def list_cases(
    session: Session, status: CaseStatusFilter, limit: int, offset: int
) -> tuple[list[InvestigationCase], int]:
    query = select(InvestigationCase)
    if status != "all":
        query = query.where(InvestigationCase.status == status)
    total = session.scalar(select(func.count()).select_from(query.subquery())) or 0
    items = session.scalars(
        query.order_by(InvestigationCase.updated_at.desc(), InvestigationCase.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return list(items), total


def get_case(session: Session, case_id: uuid.UUID) -> InvestigationCase:
    case = session.get(InvestigationCase, case_id)
    if case is None:
        raise CaseNotFound()
    return case


def update_case(session: Session, case_id: uuid.UUID, data: CaseUpdate) -> InvestigationCase:
    case = get_case(session, case_id)
    if case.is_archived:
        raise CaseArchived()
    changes = data.model_dump(exclude_unset=True)
    if changes:
        for field, value in changes.items():
            setattr(case, field, value)
        case.updated_at = utcnow()
        session.commit()
        logger.info("case updated", extra={"case_id": str(case.id), "fields": sorted(changes)})
    return case


def archive_case(session: Session, case_id: uuid.UUID) -> InvestigationCase:
    """Idempotent: archiving an archived case returns it unchanged."""
    case = get_case(session, case_id)
    if not case.is_archived:
        now = utcnow()
        case.status = CaseStatus.ARCHIVED.value
        case.archived_at = now
        case.updated_at = now
        session.commit()
        logger.info("case archived", extra={"case_id": str(case.id)})
    return case


def reopen_case(session: Session, case_id: uuid.UUID) -> InvestigationCase:
    """Idempotent: reopening an active case returns it unchanged."""
    case = get_case(session, case_id)
    if case.is_archived:
        case.status = CaseStatus.ACTIVE.value
        case.archived_at = None
        case.updated_at = utcnow()
        session.commit()
        logger.info("case reopened", extra={"case_id": str(case.id)})
    return case
