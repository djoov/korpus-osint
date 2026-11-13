"""RSS 2.0, RSS 1.0 (RDF), and Atom 1.0 parsing.

The feed document is untrusted XML. lxml (libxml2) is configured not to load DTDs,
not to resolve entities, and not to touch the network, so XXE and entity-expansion
attacks have nothing to work with. `recover` tolerates the small mistakes common in
real feeds (an unescaped `&`, a stray tag).

Only what Korpus needs is read: per entry the link, title, author, and dates. Entry
summaries and content are not kept: the linked article is fetched and captured itself.
"""

import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Literal
from urllib.parse import urljoin, urlsplit

from lxml import etree

ADAPTER = "rss/0.1"

ATOM = "http://www.w3.org/2005/Atom"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RSS1 = "http://purl.org/rss/1.0/"
DC = "http://purl.org/dc/elements/1.1/"

TITLE_MAX = 1000
AUTHOR_MAX = 500
DATE_RAW_MAX = 200
URL_MAX = 4096

FeedFormat = Literal["rss", "rdf", "atom"]

_WEB_PAGE = "This address serves a web page, not an RSS or Atom feed."


class FeedParseError(Exception):
    """The bytes are not a readable RSS or Atom feed."""


@dataclass(frozen=True)
class FeedEntry:
    link: str | None  # absolute; None if the entry has no usable http(s) link
    title: str | None
    author: str | None
    published_at: datetime | None
    published_at_raw: str | None
    sort_date: datetime | None  # published, else updated; only used to pick the newest


@dataclass(frozen=True)
class ParsedFeed:
    format: FeedFormat
    title: str | None
    site_url: str | None
    entries: list[FeedEntry]


_TAG = re.compile(r"<[^>]{0,1000}>")
_ENTITY = re.compile(r"&(#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);", re.IGNORECASE)
_SPACE = re.compile(r"\s+")
_EMAIL_WITH_NAME = re.compile(r"^\s*\S+@\S+\s*\((.+)\)\s*$")
_EMAIL = re.compile(r"\S+@\S+\.\S+")


def _xml_parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        recover=True,
        remove_comments=True,
        remove_pis=True,
    )


def _local(el: etree._Element) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _ns(el: etree._Element) -> str | None:
    return etree.QName(el).namespace if isinstance(el.tag, str) else None


def _children(el: etree._Element, name: str, ns: str | None = "*") -> list[etree._Element]:
    """Direct children with local name `name`; `ns="*"` matches any namespace."""
    return [c for c in el if _local(c) == name and (ns == "*" or _ns(c) == ns)]


def _first(el: etree._Element, name: str, ns: str | None = "*") -> etree._Element | None:
    found = _children(el, name, ns)
    return found[0] if found else None


def _clean(value: str | None, limit: int) -> str | None:
    """Plain text: tags removed (titles are often escaped HTML), entities decoded,
    whitespace collapsed."""
    if value is None:
        return None
    if "&" in value and _ENTITY.search(value):
        value = html.unescape(value)  # RSS titles are often HTML escaped once more
    if "<" in value:
        value = _TAG.sub(" ", value)
    value = _SPACE.sub(" ", value).strip()
    return value[:limit] or None


def _text(el: etree._Element | None, limit: int = TITLE_MAX) -> str | None:
    if el is None:
        return None
    return _clean("".join(el.itertext()), limit)


def _author(raw: str | None) -> str | None:
    """A byline, not an e-mail address. RSS `<author>` is `email (Name)`: keep the name,
    drop a bare address (personal data that the source record does not need)."""
    if not raw:
        return None
    match = _EMAIL_WITH_NAME.match(raw)
    if match:
        return _clean(match.group(1), AUTHOR_MAX)
    if _EMAIL.fullmatch(raw.strip()):
        return None
    return _clean(raw, AUTHOR_MAX)


def parse_date(raw: str | None) -> datetime | None:
    """RFC 822 (RSS) or ISO 8601 (Atom, Dublin Core). Times without a zone are taken as
    UTC; the original string is kept separately for the reader to judge."""
    if not raw:
        return None
    value = raw.strip()
    parsed: datetime | None = None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if not 1970 <= parsed.year <= 2200:
        return None
    return parsed


def _http_url(href: str | None, base: str) -> str | None:
    if not href:
        return None
    href = href.strip()
    if not href or len(href) > URL_MAX:
        return None
    try:
        url = urljoin(base, href)
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        return None
    return url if scheme in ("http", "https") else None


def _base(el: etree._Element, fallback: str) -> str:
    """xml:base in effect for `el` (Atom allows relative links), else the feed URL."""
    try:
        base = el.base
    except ValueError:
        base = None
    return urljoin(fallback, base) if base else fallback


# --- RSS 2.0 and RSS 1.0 ----------------------------------------------------------


def _rss_entry(item: etree._Element, base: str) -> FeedEntry:
    link = _http_url(_text(_first(item, "link"), URL_MAX), base)
    if link is None:
        guid = _first(item, "guid")
        if guid is not None and guid.get("isPermaLink", "true").lower() != "false":
            link = _http_url(_text(guid, URL_MAX), base)
    if link is None:
        about = item.get(f"{{{RDF}}}about")  # RSS 1.0 items name their URL here
        link = _http_url(about, base)

    raw_date = _text(_first(item, "pubDate"), DATE_RAW_MAX) or _text(
        _first(item, "date", DC), DATE_RAW_MAX
    )
    published = parse_date(raw_date)
    author = _author(_text(_first(item, "creator", DC), AUTHOR_MAX)) or _author(
        _text(_first(item, "author"), AUTHOR_MAX)
    )
    return FeedEntry(
        link=link,
        title=_text(_first(item, "title")),
        author=author,
        published_at=published,
        published_at_raw=raw_date,
        sort_date=published,
    )


def _parse_rss(root: etree._Element, base: str) -> ParsedFeed:
    channel = _first(root, "channel")
    if channel is None:
        raise FeedParseError("The RSS document has no channel.")
    return ParsedFeed(
        format="rss",
        title=_text(_first(channel, "title")),
        site_url=_http_url(_text(_first(channel, "link"), URL_MAX), base),
        entries=[_rss_entry(item, base) for item in _children(channel, "item")],
    )


def _parse_rdf(root: etree._Element, base: str) -> ParsedFeed:
    channel = _first(root, "channel", RSS1)
    # In RSS 1.0 the items are siblings of the channel, not children.
    items = _children(root, "item", RSS1)
    if channel is None and not items:
        raise FeedParseError("The RDF document is not an RSS 1.0 feed.")
    return ParsedFeed(
        format="rdf",
        title=_text(_first(channel, "title")) if channel is not None else None,
        site_url=(
            _http_url(_text(_first(channel, "link"), URL_MAX), base)
            if channel is not None
            else None
        ),
        entries=[_rss_entry(item, base) for item in items],
    )


# --- Atom -------------------------------------------------------------------------


def _atom_link(el: etree._Element, base: str) -> str | None:
    """The `alternate` link (rel missing means alternate), preferring HTML."""
    candidates = [
        link
        for link in _children(el, "link", ATOM)
        if link.get("rel", "alternate") == "alternate" and link.get("href")
    ]
    candidates.sort(key=lambda link: link.get("type", "text/html") not in ("text/html", ""))
    for link in candidates:
        url = _http_url(link.get("href"), _base(link, base))
        if url:
            return url
    return None


def _atom_entry(entry: etree._Element, base: str) -> FeedEntry:
    raw_published = _text(_first(entry, "published", ATOM), DATE_RAW_MAX)
    raw_updated = _text(_first(entry, "updated", ATOM), DATE_RAW_MAX)
    published = parse_date(raw_published)
    author_el = _first(entry, "author", ATOM)
    author = (
        _author(_text(_first(author_el, "name", ATOM), AUTHOR_MAX))
        if author_el is not None
        else None
    )
    return FeedEntry(
        link=_atom_link(entry, base),
        title=_text(_first(entry, "title", ATOM)),
        author=author,
        # `updated` is when the entry last changed, not a publication date.
        published_at=published,
        published_at_raw=raw_published if published else None,
        sort_date=published or parse_date(raw_updated),
    )


def _parse_atom(root: etree._Element, base: str) -> ParsedFeed:
    return ParsedFeed(
        format="atom",
        title=_text(_first(root, "title", ATOM)),
        site_url=_atom_link(root, base),
        entries=[_atom_entry(e, base) for e in _children(root, "entry", ATOM)],
    )


# --- entry point --------------------------------------------------------------------


def parse_feed(data: bytes, base_url: str) -> ParsedFeed:
    """Parse feed bytes. Relative links resolve against `base_url` (the feed's final URL)."""
    if not data.strip():
        raise FeedParseError("The feed is empty.")
    head = data[:512].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html")):
        raise FeedParseError(_WEB_PAGE)
    try:
        root = etree.fromstring(data, _xml_parser(), base_url=base_url)
    except etree.XMLSyntaxError as exc:
        raise FeedParseError("The feed is not readable XML.") from exc
    if root is None or not isinstance(root.tag, str):
        raise FeedParseError("The feed is not readable XML.")
    name, ns = _local(root), _ns(root)
    if name == "rss":
        return _parse_rss(root, base_url)
    if name == "RDF" and ns == RDF:
        return _parse_rdf(root, base_url)
    if name == "feed" and ns == ATOM:
        return _parse_atom(root, base_url)
    if name.lower() == "html":
        raise FeedParseError(_WEB_PAGE)
    raise FeedParseError("The document is XML but not an RSS or Atom feed.")


def newest(entries: list[FeedEntry], limit: int) -> list[FeedEntry]:
    """The `limit` newest entries that have a link.

    If every such entry has a date, they are ordered by it; otherwise the feed's own
    order is kept (feeds list newest first by convention)."""
    linked = [e for e in entries if e.link]
    if linked and all(e.sort_date is not None for e in linked):
        linked = sorted(linked, key=lambda e: e.sort_date, reverse=True)  # type: ignore[arg-type,return-value]
    return linked[:limit]
