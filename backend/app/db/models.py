"""Imports every ORM model so `Base.metadata` is complete (used by Alembic and tests)."""

from app.cases.models import InvestigationCase
from app.discovery.models import DiscoveryResult, DiscoverySearch
from app.feeds.models import Feed
from app.jobs.models import IngestionJob
from app.rag.models import Chunk, ChunkEmbedding, Inquiry, InquiryExcerpt
from app.sources.models import Document, Source

__all__ = [
    "Chunk",
    "ChunkEmbedding",
    "DiscoveryResult",
    "DiscoverySearch",
    "Document",
    "Feed",
    "IngestionJob",
    "Inquiry",
    "InquiryExcerpt",
    "InvestigationCase",
    "Source",
]
