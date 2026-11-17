"""Gives answering priority over indexing on the one local GPU (RAG_DESIGN.md §11).

The embedding model and the answering model do not fit in this machine's VRAM together
(§9), and an answer is interactive while indexing is not. While any answer is being
generated, indexing waits between chunks. Worker threads share one gate because the
worker runs in the API process (ADR-0006).
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager


class ModelGate:
    def __init__(self) -> None:
        self._idle = threading.Condition()
        self._generating = 0

    @contextmanager
    def generating(self) -> Iterator[None]:
        with self._idle:
            self._generating += 1
        try:
            yield
        finally:
            with self._idle:
                self._generating -= 1
                self._idle.notify_all()

    @property
    def busy(self) -> bool:
        with self._idle:
            return self._generating > 0

    def wait_until_idle(self, timeout_s: float) -> bool:
        """Block until no answer is being generated. False if still busy after `timeout_s`."""
        with self._idle:
            return self._idle.wait_for(lambda: self._generating == 0, timeout_s)
