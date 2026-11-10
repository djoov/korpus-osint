"""Run the API with host/port from settings: `uv run python -m app`."""

import logging
import sys

import uvicorn

from app.core.config import Settings, get_settings, is_loopback
from app.core.logging import configure_logging

logger = logging.getLogger("korpus")


def check_bind_address(settings: Settings) -> str | None:
    """Return an error message if the bind address is not allowed (ADR-0003)."""
    if is_loopback(settings.host):
        return None
    if settings.allow_remote:
        logger.warning(
            "API bound to a non-loopback address without authentication",
            extra={"host": settings.host},
        )
        return None
    return (
        f"Refusing to bind to non-loopback address {settings.host!r}: Korpus has no "
        "authentication (ADR-0003). Use 127.0.0.1, or set KORPUS_ALLOW_REMOTE=true "
        "if you accept the risk."
    )


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    error = check_bind_address(settings)
    if error:
        logger.error(error)
        sys.exit(2)
    reload = settings.env == "development"
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=reload,
        reload_dirs=["app"] if reload else None,
        log_config=None,  # keep our JSON logging instead of uvicorn's default config
    )


if __name__ == "__main__":
    main()
