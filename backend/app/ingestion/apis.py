"""Documented APIs that robots.txt does not govern (FETCH_POLICY.md §7.1).

robots.txt is written for crawlers of web pages. Some operators disallow their API paths
there while documenting the same API for automated clients under their own rules (a
User-Agent that identifies the client, a request rate, `Retry-After`). Only the exact
endpoints listed here skip the robots.txt check, and only for `api` fetches made by a
discovery adapter. Every other check of the fetch policy still applies.
"""

from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class DocumentedApi:
    host: str
    path: str
    documentation: str  # where the operator documents the API's rules for clients


DOCUMENTED_APIS: tuple[DocumentedApi, ...] = (
    DocumentedApi(
        host="www.wikidata.org",
        path="/w/api.php",
        documentation="https://www.mediawiki.org/wiki/API:Etiquette",
    ),
)


def is_documented_api(url: str) -> bool:
    """True for an https URL whose host and path exactly match a listed endpoint."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    return any(api.host == host and api.path == parts.path for api in DOCUMENTED_APIS)
