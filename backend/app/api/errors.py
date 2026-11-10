"""Exception handlers producing the uniform error body:

{"error": {"code": "<stable_code>", "message": "<human text>", "details": <optional>}}
"""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import ApiError

logger = logging.getLogger("korpus.api")

_HTTP_CODES = {
    400: "bad_request",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
}


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any = None


class ErrorBody(BaseModel):
    error: ErrorDetail


# For OpenAPI: documents the error shape on routers.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorBody} for status in (403, 404, 409, 422, 503)
}


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    return JSONResponse(
        status_code=status_code, content=jsonable_encoder({"error": body}), headers=headers
    )


async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.details)


async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _HTTP_CODES.get(exc.status_code, "http_error")
    return error_response(exc.status_code, code, str(exc.detail), headers=exc.headers)


async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Drop the echoed input: it may be large or contain personal data.
    details = [
        {k: v for k, v in err.items() if k in ("loc", "msg", "type")} for err in exc.errors()
    ]
    return error_response(422, "validation_error", "The request is invalid.", details)


async def _database_unavailable(_: Request, exc: Exception) -> JSONResponse:
    # The message names host and port only; psycopg never includes the password.
    logger.error("database unavailable", extra={"error": type(exc).__name__})
    return error_response(
        503,
        "database_unavailable",
        "The database is not reachable. Is it running? (docker compose up -d --wait)",
    )


def register_error_handlers(app: FastAPI) -> None:
    # Starlette types handlers as (Request, Exception); each handler narrows its own type.
    app.add_exception_handler(ApiError, _api_error)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_error)  # type: ignore[arg-type]
    app.add_exception_handler(OperationalError, _database_unavailable)
