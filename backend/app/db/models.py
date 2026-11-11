"""Imports every ORM model so `Base.metadata` is complete (used by Alembic and tests)."""

from app.cases.models import InvestigationCase
from app.jobs.models import IngestionJob
from app.sources.models import Document, Source

__all__ = ["Document", "IngestionJob", "InvestigationCase", "Source"]
