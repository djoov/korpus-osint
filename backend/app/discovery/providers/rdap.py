"""RDAP domain and network lookup, adapter `rdap/0.1` (OSINT_DESIGN.md §1.3, §7, §13).

- Input: a domain name or a public IP address, validated strictly before it becomes part
  of an outbound URL (no path, query, or private address can be smuggled in).
- `https://rdap.org/{domain|ip}/{target}` redirects once to the responsible registry; the
  fetcher re-checks every hop (FETCH_POLICY.md §2–3, robots.txt, size limits).
- A registry knows registered domains only: `www.kompas.co.id` is 404, `kompas.co.id` is
  found. On 404 the leftmost label is dropped, at most twice, down to two labels.
- Kept: registrar, dates, status, name servers, DNSSEC, handle; for a network: name,
  range, type, and the organization holding it with its country. **Discarded:** every
  contact detail (e-mail, phone, postal address), entities of kind `individual`, nested
  contact entities (abuse, administrative, technical), remarks, and notices.
"""

import ipaddress
import json
import logging
import re
import time
from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from app.discovery.contract import (
    DiscoveredItem,
    ProviderError,
    SourceFields,
    from_fetch_error,
    retry_after_seconds,
)
from app.discovery.limiter import ProviderLimiter
from app.ingestion.collect import Collected
from app.ingestion.extract import Extraction
from app.ingestion.fetcher import SafeFetcher
from app.ingestion.urls import is_public_ip
from app.jobs.queue import JobError
from app.sources.models import RetrievalMethod, Source, SourceType

logger = logging.getLogger("korpus.discovery")

BASE = "https://rdap.org"
ACCEPT = "application/rdap+json, application/json"
JOB_MAX_WAIT_S = 60.0
DEFAULT_COOL_DOWN_S = 10.0
MAX_COOL_DOWN_S = 300.0
MAX_PARENT_TRIES = 2
MAX_STRING = 300
MAX_NAMESERVERS = 20

HEADER = "RDAP registration record (registry data as published; not verified by Korpus)"
_LABEL = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")
_URL_RE = re.compile(r"https://rdap\.org/(domain|ip)/([^/?#]+)")
# Events that describe the registration itself; "last update of RDAP database" does not.
_EVENTS = {"registration": "Registered", "expiration": "Expires", "last changed": "Last changed"}


class InvalidTarget(ValueError):
    """The text is not a domain name or a public IP address."""


def parse_target(text: str) -> tuple[str, str]:
    """`("domain", "kompas.co.id")` or `("ip", "8.8.8.8")`.

    Accepts a bare domain, an IP address, or a URL (its host is used). Internationalized
    names become IDNA (punycode). Private, loopback, and reserved addresses are refused.
    """
    value = text.strip()
    if "://" in value:
        value = value.split("://", 1)[1]
    value = re.split(r"[/?#]", value, maxsplit=1)[0]
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    elif value.count(":") == 1:  # host:port
        value = value.split(":", 1)[0]
    value = value.rstrip(".")
    if not value:
        raise InvalidTarget("Enter a domain name or an IP address.")
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        address = None
    if address is not None:
        if not is_public_ip(str(address)):
            raise InvalidTarget("Only public IP addresses can be looked up.")
        return "ip", address.compressed
    try:
        ascii_name = value.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise InvalidTarget("This is not a valid domain name.") from exc
    labels = ascii_name.split(".")
    if len(labels) < 2 or len(ascii_name) > 253 or not all(_LABEL.fullmatch(lb) for lb in labels):
        raise InvalidTarget("Enter a domain name such as example.co.id, or an IP address.")
    if labels[-1].isdigit():
        raise InvalidTarget("This is not a valid domain name.")
    return "domain", ascii_name


def rdap_url(kind: str, target: str) -> str:
    return f"{BASE}/{kind}/{target}"


# --- filtering (pure) --------------------------------------------------------------


def _text(value: Any) -> str | None:
    return value.strip()[:MAX_STRING] if isinstance(value, str) and value.strip() else None


def _vcard(entity: Mapping[str, Any]) -> dict[str, Any]:
    """`fn`, `kind`, and the country of a vCard; nothing else is read."""
    out: dict[str, Any] = {}
    card = entity.get("vcardArray")
    if not (isinstance(card, list) and len(card) == 2 and isinstance(card[1], list)):
        return out
    for item in card[1]:
        if not (isinstance(item, list) and len(item) >= 4):
            continue
        name, params, value = item[0], item[1], item[3]
        if name in ("fn", "kind"):
            text = _text(value)
            if text:
                out.setdefault(name, text)
        elif name == "adr":
            country = None
            if isinstance(value, list) and len(value) >= 7:
                country = _text(value[6])
            if not country and isinstance(params, dict):
                label = params.get("label")
                if isinstance(label, str) and label.strip():
                    country = _text(label.strip().splitlines()[-1])  # last line: the country
            if country:
                out.setdefault("country", country)
    return out


def _organization(entities: Any, role: str) -> dict[str, Any] | None:
    """The first top-level entity with `role` that is an organization: name and country.
    Individuals are skipped; nested entities (contacts) are never read."""
    if not isinstance(entities, list):
        return None
    for entity in entities:
        if not isinstance(entity, dict):
            continue
        roles = entity.get("roles")
        if not (isinstance(roles, list) and role in roles):
            continue
        card = _vcard(entity)
        if card.get("kind") == "individual" or not card.get("fn"):
            continue
        if role != "registrar" and card.get("kind") not in ("org", None):
            continue
        org: dict[str, Any] = {"name": card["fn"]}
        if role != "registrar" and card.get("country"):
            org["country"] = card["country"]
        ids = entity.get("publicIds")
        if role == "registrar" and isinstance(ids, list):
            iana = [
                _text(p.get("identifier"))
                for p in ids
                if isinstance(p, dict) and p.get("type") == "IANA Registrar ID"
            ]
            if iana and iana[0]:
                org["iana_id"] = iana[0]
        return org
    return None


def _events(raw: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(raw, list):
        for event in raw:
            if isinstance(event, dict) and event.get("eventAction") in _EVENTS:
                date = _text(event.get("eventDate"))
                if date:
                    out.setdefault(str(event["eventAction"]), date[:10])
    return out


def _strings(raw: Any, limit: int = 20) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [t for t in (_text(x) for x in raw[:limit]) if t]


def filter_record(raw: Mapping[str, Any], kind: str) -> dict[str, Any]:
    """Only what Korpus keeps of an RDAP domain or IP network object."""
    if kind == "domain":
        if raw.get("objectClassName") not in (None, "domain"):
            raise ProviderError("provider_response_invalid", "RDAP did not return a domain.")
        name = _text(raw.get("ldhName"))
        if not name:
            raise ProviderError("provider_response_invalid", "RDAP returned no domain name.")
        servers = []
        if isinstance(raw.get("nameservers"), list):
            for ns in raw["nameservers"][:MAX_NAMESERVERS]:
                if isinstance(ns, dict) and _text(ns.get("ldhName")):
                    servers.append(str(_text(ns.get("ldhName"))).lower())
        secure = raw.get("secureDNS")
        record: dict[str, Any] = {
            "kind": "domain",
            "name": name.lower(),
            "unicode_name": _text(raw.get("unicodeName")),
            "handle": _text(raw.get("handle")),
            "status": _strings(raw.get("status")),
            "events": _events(raw.get("events")),
            "nameservers": servers,
            "dnssec": secure.get("delegationSigned")
            if isinstance(secure, dict) and isinstance(secure.get("delegationSigned"), bool)
            else None,
            "registrar": _organization(raw.get("entities"), "registrar"),
        }
    else:
        if raw.get("objectClassName") not in (None, "ip network"):
            raise ProviderError("provider_response_invalid", "RDAP did not return a network.")
        start, end = _text(raw.get("startAddress")), _text(raw.get("endAddress"))
        if not (start and end):
            raise ProviderError("provider_response_invalid", "RDAP returned no address range.")
        record = {
            "kind": "ip",
            "name": _text(raw.get("name")),
            "handle": _text(raw.get("handle")),
            "range": f"{start} – {end}",
            "ip_version": _text(raw.get("ipVersion")),
            "type": _text(raw.get("type")),
            "country": _text(raw.get("country")),
            "parent_handle": _text(raw.get("parentHandle")),
            "status": _strings(raw.get("status")),
            "events": _events(raw.get("events")),
            "holder": _organization(raw.get("entities"), "registrant"),
        }
    return {k: v for k, v in record.items() if v not in (None, [], {})}


# --- rendering (pure) --------------------------------------------------------------


def render_record(record: Mapping[str, Any], served_by: str, query: str) -> str:
    """Plain text that is indexed and cited."""
    lines = [HEADER, ""]
    events = record.get("events", {})
    if record["kind"] == "domain":
        name = record["name"]
        unicode_name = record.get("unicode_name")
        lines.append(f"Domain: {name}" + (f" ({unicode_name})" if unicode_name else ""))
        registrar = record.get("registrar")
        if registrar:
            iana = (
                f" (IANA registrar ID {registrar['iana_id']})" if registrar.get("iana_id") else ""
            )
            lines.append(f"Registrar: {registrar['name']}{iana}")
    else:
        lines.append(f"IP network: {record['range']}")
        if record.get("name"):
            lines.append(f"Network name: {record['name']}")
        holder = record.get("holder")
        if holder:
            where = f", {holder['country']}" if holder.get("country") else ""
            lines.append(f"Held by: {holder['name']}{where}")
        if record.get("country"):
            lines.append(f"Country: {record['country']}")
        if record.get("type"):
            lines.append(f"Allocation type: {record['type']}")
    for action, label in _EVENTS.items():
        if action in events:
            lines.append(f"{label}: {events[action]}")
    if record.get("status"):
        lines.append(f"Status: {', '.join(record['status'])}")
    if record.get("nameservers"):
        lines.append(f"Name servers: {', '.join(record['nameservers'])}")
    if "dnssec" in record:
        lines.append(f"DNSSEC: {'signed' if record['dnssec'] else 'not signed'}")
    if record.get("handle"):
        lines.append(f"Registry handle: {record['handle']}")
    if query and query != record.get("name"):
        lines.append(f"Looked up as: {query}")
    lines += [
        "",
        f"Retrieved from {served_by} via rdap.org. Contact details are not stored by Korpus.",
    ]
    return "\n".join(lines)


def _summary(record: Mapping[str, Any]) -> dict[str, Any]:
    """What the result list shows."""
    events = record.get("events", {})
    details: dict[str, Any] = {"kind": record["kind"]}
    if record["kind"] == "domain":
        if record.get("registrar"):
            details["registrar"] = record["registrar"]["name"]
        if record.get("nameservers"):
            details["nameservers"] = len(record["nameservers"])
    else:
        details["range"] = record["range"]
        if record.get("holder"):
            details["holder"] = record["holder"]["name"]
        if record.get("name"):
            details["network"] = record["name"]
    for action in ("registration", "expiration"):
        if action in events:
            details[action] = events[action]
    return details


# --- adapter -----------------------------------------------------------------------


class RdapAdapter:
    name = "rdap"
    version = "0.1"
    label = "RDAP"
    retrieval_method = RetrievalMethod.RDAP.value
    sends_to = "rdap.org"

    def __init__(
        self, fetcher: SafeFetcher, limiter: ProviderLimiter, *, max_wait_s: float = 10.0
    ) -> None:
        self._fetcher = fetcher
        self._limiter = limiter
        self._max_wait_s = max_wait_s

    @property
    def adapter(self) -> str:
        return f"{self.name}/{self.version}"

    def cooling_down_for(self) -> float:
        return self._limiter.cooling_down_for()

    def _get(self, url: str, max_wait_s: float) -> tuple[dict[str, Any], str] | None:
        """The parsed object and the registry URL that served it, or None for 404."""
        started = time.monotonic()
        with self._limiter.slot(max_wait_s):
            try:
                result = self._fetcher.fetch(url, purpose="api", accept=ACCEPT)
            except JobError as error:
                if error.code == "http_404":
                    return None
                provider_error = from_fetch_error(error, self.label)
                if provider_error.code == "provider_rate_limited":
                    self._limiter.cool_down(
                        retry_after_seconds(error.retry_after, DEFAULT_COOL_DOWN_S, MAX_COOL_DOWN_S)
                    )
                logger.info(
                    "provider call failed",
                    extra={
                        "provider": self.name,
                        "error_code": provider_error.code,
                        "duration_ms": round((time.monotonic() - started) * 1000),
                    },
                )
                raise provider_error from error
        try:
            data = json.loads(result.body)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                "provider_response_invalid", "RDAP did not answer with JSON."
            ) from exc
        if not isinstance(data, dict):
            raise ProviderError("provider_response_invalid", "Unexpected answer from RDAP.")
        logger.info(
            "provider call completed",
            extra={
                "provider": self.name,
                "bytes": len(result.body),
                "redirects": result.redirects,
                "duration_ms": round((time.monotonic() - started) * 1000),
            },
        )
        return data, result.final_url

    def lookup(self, query: str, max_wait_s: float) -> tuple[dict[str, Any], str, str] | None:
        """(filtered record, registry URL, canonical rdap.org URL), or None if not found."""
        try:
            kind, target = parse_target(query)
        except InvalidTarget as exc:
            raise ProviderError("provider_query_rejected", str(exc)) from exc
        candidates = [target]
        if kind == "domain":
            labels = target.split(".")
            for drop in range(1, MAX_PARENT_TRIES + 1):
                if len(labels) - drop >= 2:
                    candidates.append(".".join(labels[drop:]))
        for candidate in candidates:
            url = rdap_url(kind, candidate)
            found = self._get(url, max_wait_s)
            if found is not None:
                raw, served_by = found
                return filter_record(raw, kind), served_by, url
        return None

    def search(self, query: str, params: Mapping[str, Any]) -> list[DiscoveredItem]:
        found = self.lookup(query, self._max_wait_s)
        if found is None:
            return []
        record, _served_by, url = found
        return [
            DiscoveredItem(
                external_id=record["name"] if record["kind"] == "domain" else record["range"],
                url=url,
                title=record.get("name") if record["kind"] == "domain" else record["range"],
                details=_summary(record),
            )
        ]

    def source_fields(self, item: DiscoveredItem) -> SourceFields:
        return SourceFields(
            source_type=SourceType.RDAP_RECORD.value,
            retrieval_method=self.retrieval_method,
            source_name="RDAP",
        )

    def collect(self, session: Session, source: Source) -> Collected:
        match = _URL_RE.fullmatch(source.canonical_url or "")
        if match is None:
            raise ProviderError("no_url", "The source is not an RDAP lookup URL.")
        kind = match.group(1)
        found = self._get(source.canonical_url or "", JOB_MAX_WAIT_S)
        if found is None:
            raise ProviderError("entity_not_found", "The registry no longer has this record.")
        raw, served_by = found
        record = filter_record(raw, kind)
        record["served_by"] = served_by
        title = record.get("name") if kind == "domain" else record.get("range")
        body = json.dumps(record, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
        return Collected(
            body=body,
            content_type="application/json",
            extraction=Extraction(
                text=render_record(record, served_by, match.group(2)),
                parser=self.adapter,
                title=f"RDAP: {title}",
                site_name="RDAP",
            ),
            final_url=served_by,
        )
