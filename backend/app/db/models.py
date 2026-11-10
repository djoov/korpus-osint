"""Imports every ORM model so `Base.metadata` is complete (used by Alembic and tests)."""

from app.cases.models import InvestigationCase

__all__ = ["InvestigationCase"]
