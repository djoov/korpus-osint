"""Text extraction from captured bytes. Parsers receive bytes and return text; they never
fetch anything and never execute content."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Extraction:
    text: str  # normalized; "" means nothing extractable (parse_status "empty")
    parser: str  # name/version, stored on the document
    title: str | None = None
    author: str | None = None
    site_name: str | None = None
    published_at: datetime | None = None
    published_at_raw: str | None = None
    language: str | None = None
    page_count: int | None = None


class ExtractionError(Exception):
    """The bytes could not be turned into text (parse_status "failed")."""
