"""Run the API with host/port from settings: `uv run python -m app`."""

import ipaddress
import logging

import uvicorn

from app.core.config import get_settings
from app.core.logging import configure_logging


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    if not _is_loopback(settings.host):
        logging.getLogger("korpus").warning(
            "API bound to a non-loopback address without authentication",
            extra={"host": settings.host},
        )
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=settings.env == "development",
        reload_dirs=["app"],
        log_config=None,  # keep our JSON logging instead of uvicorn's default config
    )


if __name__ == "__main__":
    main()
