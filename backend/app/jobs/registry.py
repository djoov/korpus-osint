"""Maps job kinds to handlers."""

from collections.abc import Mapping

from app.core.config import Settings
from app.feeds.poller import PollFeedHandler
from app.ingestion.collect import Collector
from app.ingestion.fetcher import FetchLimits, SafeFetcher, user_agent
from app.ingestion.handlers import FetchSourceHandler, ParseDocumentHandler
from app.ingestion.robots import RobotsCache
from app.jobs.models import JobKind
from app.jobs.worker import JobHandler
from app.rag.answering import AnswerInquiryHandler, AnswerSettings
from app.rag.embeddings import EmbeddingProvider
from app.rag.gate import ModelGate
from app.rag.indexing import IndexDocumentHandler, IndexProgress
from app.rag.progress import AnswerProgress
from app.rag.providers import ProviderChain
from app.storage.blobs import BlobStore


def build_fetcher(settings: Settings) -> SafeFetcher:
    fetcher = SafeFetcher(
        FetchLimits(
            connect_timeout_s=settings.fetch_connect_timeout_s,
            read_timeout_s=settings.fetch_read_timeout_s,
            total_timeout_s=settings.fetch_total_timeout_s,
            max_html_bytes=settings.fetch_max_html_bytes,
            max_pdf_bytes=settings.fetch_max_pdf_bytes,
            max_feed_bytes=settings.fetch_max_feed_bytes,
        ),
        user_agent=user_agent(settings.contact),
    )
    fetcher.robots = RobotsCache(fetcher)  # robots.txt itself is fetched without a robots check
    return fetcher


def build_handlers(
    settings: Settings,
    blobs: BlobStore,
    embeddings: EmbeddingProvider,
    progress: IndexProgress,
    generation: ProviderChain,
    gate: ModelGate,
    answer_progress: AnswerProgress | None = None,
    *,
    fetcher: SafeFetcher | None = None,
    collectors: Mapping[str, Collector] | None = None,
    discover: JobHandler | None = None,
) -> Mapping[str, JobHandler]:
    # One fetcher for every kind (and for discovery lookups in requests), so the per-host
    # politeness delay and the robots.txt cache are shared.
    fetcher = fetcher or build_fetcher(settings)
    handlers: dict[str, JobHandler] = {
        JobKind.FETCH_SOURCE.value: FetchSourceHandler(fetcher, blobs, collectors),
        JobKind.PARSE_DOCUMENT.value: ParseDocumentHandler(blobs, settings.parse_max_pdf_pages),
        JobKind.POLL_FEED.value: PollFeedHandler(fetcher, settings.feed_max_entries_per_poll),
        JobKind.INDEX_DOCUMENT.value: IndexDocumentHandler(embeddings, progress, gate=gate),
        JobKind.ANSWER_INQUIRY.value: AnswerInquiryHandler(
            embeddings,
            generation,
            gate,
            AnswerSettings(
                top_k=settings.retrieval_top_k,
                per_source=settings.retrieval_per_source,
                min_score=settings.retrieval_min_score,
                relative_window=settings.retrieval_relative_window,
                support_min_score=settings.support_min_score,
            ),
            progress=answer_progress,
        ),
    }
    if discover is not None:
        handlers[JobKind.DISCOVER_SEARCH.value] = discover
    return handlers
