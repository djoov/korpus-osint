"""Domain errors that map to a stable API error code (docs/API_CONVENTIONS.md)."""

from typing import Any


class ApiError(Exception):
    """Base class for expected errors. Subclasses set the class attributes."""

    status_code: int = 400
    code: str = "bad_request"
    message: str = "The request could not be processed."

    def __init__(self, message: str | None = None, details: Any = None) -> None:
        if message is not None:
            self.message = message
        self.details = details
        super().__init__(self.message)
