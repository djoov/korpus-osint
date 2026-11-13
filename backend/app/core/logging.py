"""Structured JSON logging.

Each record is one JSON object per line. Output is ASCII-only (non-ASCII is escaped),
so a Windows console using cp1252 cannot crash on source text inside log fields.
Fields whose names look like secrets are redacted.
"""

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

REDACTED = "[REDACTED]"
_SECRET_KEY = re.compile(
    r"pass(word)?|secret|token|api[_-]?key|authorization|cookie|credential", re.IGNORECASE
)

# Attributes every LogRecord has; anything else was passed via `extra=`.
_STANDARD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__.keys()) | {
    "message",
    "asctime",
    "taskName",
    "color_message",
}


def redact(value: Any) -> Any:
    """Return a copy of `value` with secret-looking keys in nested mappings redacted."""
    if isinstance(value, dict):
        return {k: REDACTED if _SECRET_KEY.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = {k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRS}
        payload.update(redact(extra))
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True, default=str)


QUIET_LOGGERS = ("httpx2", "httpcore2", "httpx", "httpcore", "charset_normalizer", "trafilatura")


def configure_logging(level: str) -> None:
    """Route all logging (including uvicorn's) through one JSON handler on stderr."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # HTTP client libraries log full request URLs, query strings included, at INFO/DEBUG.
    # FETCH_POLICY.md §10 forbids that; the fetcher logs host and outcome itself.
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
