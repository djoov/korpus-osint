"""Per-provider request limiting (OSINT_DESIGN.md §4).

One limiter per provider and process (the API and the worker share a process, ADR-0006):
at most one request in flight, a minimum gap between requests, and a cool-down after the
provider asks Korpus to slow down. The fetcher's per-host politeness still applies
underneath.
"""

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import timedelta

from app.discovery.contract import ProviderError


class ProviderLimiter:
    def __init__(
        self,
        label: str,
        min_interval_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.label = label
        self.min_interval_s = min_interval_s
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._state = threading.Lock()
        self._next_at = float("-inf")
        self._cooling_until = float("-inf")

    @contextmanager
    def slot(self, max_wait_s: float) -> Iterator[None]:
        """Waits for this provider's turn, at most `max_wait_s` in total.

        A longer wait raises a transient `provider_rate_limited` with the time to wait,
        so a request returns quickly and a job is rescheduled instead of blocking a worker.
        """
        started = self._clock()
        if not self._lock.acquire(timeout=max_wait_s):
            raise ProviderError(
                "provider_rate_limited",
                f"Another request to {self.label} is still running.",
                transient=True,
                retry_after=timedelta(seconds=self.min_interval_s),
                sent=False,
            )
        try:
            with self._state:
                wait = self._next_at - self._clock()
            remaining = max_wait_s - (self._clock() - started)
            if wait > remaining:
                raise ProviderError(
                    "provider_rate_limited",
                    f"{self.label} asked Korpus to slow down; try again in {wait:.0f} s.",
                    transient=True,
                    retry_after=timedelta(seconds=wait),
                    sent=False,
                )
            if wait > 0:
                self._sleep(wait)
            try:
                yield
            finally:
                with self._state:
                    self._next_at = max(self._next_at, self._clock() + self.min_interval_s)
        finally:
            self._lock.release()

    def cool_down(self, seconds: float) -> None:
        """No request before `seconds` from now (after a 429 or a `Retry-After`)."""
        with self._state:
            until = self._clock() + seconds
            self._next_at = max(self._next_at, until)
            self._cooling_until = max(self._cooling_until, until)

    def cooling_down_for(self) -> float:
        """Seconds of cool-down left, 0 when none (for the system page)."""
        with self._state:
            return max(0.0, self._cooling_until - self._clock())
