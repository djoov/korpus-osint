"""What an answer job is doing right now, for the UI (RAG_DESIGN.md §13.1).

Steps of a running inquiry, with counts and the draft the model has written so far,
shared between the worker thread and API requests in this process (ADR-0006). Nothing is
stored in the database or logged: the draft is the model's unchecked text, shown only
while the job runs and labelled as such; the checked answer replaces it.

An entry is kept after its job ends, because the worker commits the final status only
after the handler returns; a poll in between still finds the last steps. Ended entries
are dropped after `KEEP_S`, when the next job starts.
"""

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

StepKey = Literal["search", "read", "write", "check"]
KEEP_S = 60.0


@dataclass
class Step:
    key: StepKey
    started: float
    finished: float | None = None
    counts: dict[str, float] = field(default_factory=dict)


@dataclass
class _Entry:
    steps: list[Step] = field(default_factory=list)
    draft: str = ""
    ended: float | None = None


@dataclass(frozen=True)
class StepSnapshot:
    key: StepKey
    running: bool
    elapsed_ms: int
    counts: dict[str, float]


@dataclass(frozen=True)
class ProgressSnapshot:
    steps: list[StepSnapshot]
    draft: str | None


class AnswerProgress:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._clock = clock
        self._entries: dict[uuid.UUID, _Entry] = {}

    def start(self, inquiry_id: uuid.UUID) -> None:
        """A new attempt: earlier steps of this inquiry are discarded."""
        now = self._clock()
        with self._lock:
            for key in [k for k, e in self._entries.items() if e.ended and now - e.ended > KEEP_S]:
                del self._entries[key]
            self._entries[inquiry_id] = _Entry()

    def step(self, inquiry_id: uuid.UUID, key: StepKey, **counts: float) -> None:
        """Begin a step; the running one ends."""
        now = self._clock()
        with self._lock:
            entry = self._entries.get(inquiry_id)
            if entry is None:
                return
            _close(entry, now)
            entry.steps.append(Step(key, now, counts=dict(counts)))

    def count(self, inquiry_id: uuid.UUID, **counts: float) -> None:
        """Add or update counts of the current step."""
        with self._lock:
            entry = self._entries.get(inquiry_id)
            if entry is not None and entry.steps:
                entry.steps[-1].counts.update(counts)

    def draft(self, inquiry_id: uuid.UUID, text: str) -> None:
        with self._lock:
            entry = self._entries.get(inquiry_id)
            if entry is not None:
                entry.draft = text

    def end(self, inquiry_id: uuid.UUID) -> None:
        now = self._clock()
        with self._lock:
            entry = self._entries.get(inquiry_id)
            if entry is not None:
                _close(entry, now)
                entry.ended = now

    def get(self, inquiry_id: uuid.UUID) -> ProgressSnapshot | None:
        now = self._clock()
        with self._lock:
            entry = self._entries.get(inquiry_id)
            if entry is None:
                return None
            return ProgressSnapshot(
                steps=[
                    StepSnapshot(
                        key=s.key,
                        running=s.finished is None,
                        elapsed_ms=round(((s.finished or now) - s.started) * 1000),
                        counts=dict(s.counts),
                    )
                    for s in entry.steps
                ],
                draft=entry.draft or None,
            )


def _close(entry: _Entry, now: float) -> None:
    if entry.steps and entry.steps[-1].finished is None:
        entry.steps[-1].finished = now
