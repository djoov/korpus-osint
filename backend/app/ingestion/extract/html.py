"""Main-text and metadata extraction from HTML with trafilatura.

trafilatura only parses the given string here. Its own download functions are never
used: all network access goes through SafeFetcher.
"""

import logging
from datetime import UTC, datetime

import trafilatura

from app.ingestion.extract import Extraction, ExtractionError
from app.ingestion.extract.text import decode, normalize

PARSER = f"trafilatura/{trafilatura.__version__}"

# trafilatura logs parsing details at WARNING; they are noise for Korpus logs.
logging.getLogger("trafilatura").setLevel(logging.ERROR)
logging.getLogger("htmldate").setLevel(logging.ERROR)


def _date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    # htmldate gives a calendar date; store it as midnight UTC and keep the raw string.
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _clean(value: str | None, limit: int = 500) -> str | None:
    if not value:
        return None
    value = normalize(value).replace("\n", " ")
    return value[:limit] or None


def extract_html(data: bytes, declared_charset: str | None = None) -> Extraction:
    html = decode(data, declared_charset)
    try:
        text = trafilatura.extract(
            html,
            output_format="txt",
            include_comments=False,
            include_tables=True,
            include_links=False,
            include_images=False,
            # trafilatura's deduplication keeps a process-wide cache and drops paragraphs
            # it has seen more than twice, so the same page captured a third time (a
            # refetch, or the same article in another case) came out empty. The same
            # bytes must always give the same text.
            deduplicate=False,
        )
        meta = trafilatura.extract_metadata(html)
    except Exception as exc:  # parser bugs on hostile markup must not crash the job
        raise ExtractionError(f"HTML could not be parsed ({type(exc).__name__}).") from exc

    return Extraction(
        text=normalize(text or ""),
        parser=PARSER,
        title=_clean(meta.title if meta else None),
        author=_clean(meta.author if meta else None),
        site_name=_clean(meta.sitename if meta else None),
        published_at=_date(meta.date if meta else None),
        published_at_raw=(meta.date if meta else None) or None,
        language=_clean(meta.language if meta else None, 16),
    )
