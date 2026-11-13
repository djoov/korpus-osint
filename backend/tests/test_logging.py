import json
import logging
import sys

import pytest

from app.core.logging import REDACTED, JsonFormatter, configure_logging, redact


def _record(msg: str, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("korpus.test", logging.INFO, __file__, 1, msg, None, None)
    record.__dict__.update(extra)
    return record


def test_output_is_one_json_object_with_core_fields() -> None:
    line = JsonFormatter().format(_record("hello", stage="parse", duration_ms=12))

    payload = json.loads(line)
    assert payload["level"] == "INFO"
    assert payload["logger"] == "korpus.test"
    assert payload["message"] == "hello"
    assert payload["stage"] == "parse"
    assert payload["duration_ms"] == 12
    assert payload["ts"].endswith("+00:00")
    assert "\n" not in line


def test_non_ascii_text_is_escaped_so_cp1252_consoles_cannot_crash() -> None:
    line = JsonFormatter().format(_record("Laporan — Jakarta 🚨"))

    assert line.isascii()
    assert json.loads(line)["message"] == "Laporan — Jakarta 🚨"


@pytest.mark.parametrize(
    "key", ["password", "api_key", "API-KEY", "access_token", "Authorization", "client_secret"]
)
def test_secret_looking_extra_fields_are_redacted(key: str) -> None:
    payload = json.loads(JsonFormatter().format(_record("x", **{key: "hunter2"})))

    assert payload[key] == REDACTED


def test_redaction_reaches_nested_values() -> None:
    value = {"headers": {"Authorization": "Bearer abc", "accept": "json"}, "items": [{"token": 1}]}

    assert redact(value) == {
        "headers": {"Authorization": REDACTED, "accept": "json"},
        "items": [{"token": REDACTED}],
    }


def test_exception_is_included() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = _record("failed")
        record.exc_info = sys.exc_info()

    payload = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in payload["exc_info"]


def test_configure_logging_installs_single_json_handler() -> None:
    configure_logging("WARNING")
    configure_logging("WARNING")  # idempotent

    root = logging.getLogger()
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0].formatter, JsonFormatter)
    assert root.level == logging.WARNING
    assert logging.getLogger("uvicorn.access").propagate is True


def test_http_client_loggers_cannot_log_full_urls() -> None:
    # httpx2 logs "HTTP Request: GET <full URL>" at INFO; FETCH_POLICY.md §10 forbids URLs.
    configure_logging("DEBUG")

    for name in ("httpx2", "httpcore2"):
        assert not logging.getLogger(name).isEnabledFor(logging.INFO)
