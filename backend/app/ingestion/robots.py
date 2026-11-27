"""robots.txt checks (FETCH_POLICY.md §7).

- 2xx: rules apply to the "Korpus" user agent.
- 4xx (no robots.txt): everything is allowed.
- 5xx, timeout, connection error: transient; the fetch is retried later.
Results are cached per origin for one hour.
"""

import logging
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from app.ingestion.fetcher import ROBOTS_AGENT, SafeFetcher, Timeouts
from app.jobs.queue import JobError

logger = logging.getLogger("korpus.robots")

CACHE_SECONDS = 3600.0


class RobotsCache:
    def __init__(self, fetcher: SafeFetcher, clock: Callable[[], float] = time.monotonic) -> None:
        self._fetcher = fetcher
        self._clock = clock
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, RobotFileParser | None]] = {}

    @staticmethod
    def _origin(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc.lower()}"

    def _load(self, origin: str, timeouts: Timeouts | None = None) -> RobotFileParser | None:
        """Parsed rules, or None meaning 'no robots.txt: allow all'."""
        try:
            result = self._fetcher.fetch(
                f"{origin}/robots.txt", purpose="robots", timeouts=timeouts
            )
        except JobError as error:
            if error.code.startswith("http_4"):
                return None
            if error.code in ("too_large", "unsupported_content_type", "decoding_error"):
                return None  # unusable file: treat as absent
            if not error.transient:
                # Policy failures (blocked_address, url_not_allowed, too_many_redirects)
                # apply to the whole host: fail the page fetch permanently with that code.
                raise
            raise JobError(
                "robots_unavailable",
                f"robots.txt could not be checked ({error.code}).",
                transient=True,
                retry_after=error.retry_after,
            ) from error
        parser = RobotFileParser()
        parser.parse(result.body.decode("utf-8", errors="replace").splitlines())
        return parser

    def check(self, url: str, timeouts: Timeouts | None = None) -> None:
        origin = self._origin(url)
        now = self._clock()
        with self._lock:
            cached = self._cache.get(origin)
        if cached is None or now - cached[0] > CACHE_SECONDS:
            rules = self._load(origin, timeouts)
            with self._lock:
                self._cache[origin] = (now, rules)
        else:
            rules = cached[1]
        if rules is not None and not rules.can_fetch(ROBOTS_AGENT, url):
            logger.info("blocked by robots.txt", extra={"origin": origin})
            raise JobError("blocked_by_robots", "The site's robots.txt disallows this URL.")
