"""Wikidata entity lookup, adapter `wikidata/0.1` (OSINT_DESIGN.md §1.2, §6).

- Search: `wbsearchentities`, up to 10 candidates. The user picks one; namesakes are
  common (five people are labelled "Joko Widodo"), so nothing is linked automatically.
- Collect: `wbgetentities` for the chosen item, then only the allowlisted properties are
  kept, the labels of the items they point to are fetched, and the result is rendered
  as plain text. Everything else in the answer, including personal details, is dropped
  before anything is stored.
- `maxlag` is not sent: it is meant for edits and refused every read in the spike.
- Wikidata's robots.txt disallows `/w/api.php` for crawlers while Wikimedia documents it
  for automated clients; it is listed in `app/ingestion/apis.py` (FETCH_POLICY.md §7.1).
"""

import json
import logging
import re
import time
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import urlencode

from sqlalchemy.orm import Session

from app.discovery.contract import (
    DiscoveredItem,
    ProviderError,
    SourceFields,
    from_fetch_error,
    retry_after_seconds,
)
from app.discovery.limiter import ProviderLimiter
from app.discovery.models import DiscoveryResult, DiscoverySearch
from app.ingestion.collect import Collected
from app.ingestion.extract import Extraction
from app.ingestion.fetcher import SafeFetcher
from app.jobs.queue import JobError
from app.sources.models import RetrievalMethod, Source, SourceType

logger = logging.getLogger("korpus.discovery")

API = "https://www.wikidata.org/w/api.php"
ENTITY_URL = "https://www.wikidata.org/wiki/{qid}"
QID = re.compile(r"Q[1-9][0-9]{0,11}")
ENTITY_URL_RE = re.compile(r"https://www\.wikidata\.org/wiki/(Q[1-9][0-9]{0,11})")
LANGUAGES = ("id", "en")
DEFAULT_LANGUAGE = "id"
SEARCH_LIMIT = 10
LABEL_BATCH = 50  # wbgetentities accepts at most 50 IDs per request
MAX_VALUES_PER_PROPERTY = 25
MAX_ALIASES = 10
MAX_STRING = 500
HUMAN = "Q5"
JSON_ACCEPT = "application/json"
# A job waits at most this long for its turn; a request waits `max_wait_s` (settings).
JOB_MAX_WAIT_S = 60.0
DEFAULT_COOL_DOWN_S = 5.0
MAX_COOL_DOWN_S = 300.0

# What is kept (OSINT_DESIGN.md §6). Allowlists, so a property Wikidata adds later is
# dropped until someone decides it belongs here.
ANY_ITEM: dict[str, str] = {
    "P31": "Instance of",
    "P17": "Country",
    "P159": "Headquarters location",
    "P131": "Located in",
    "P571": "Inception",
    "P576": "Dissolved",
    "P856": "Official website",
    "P112": "Founded by",
    "P127": "Owned by",
    "P749": "Parent organization",
    "P355": "Subsidiary",
    "P452": "Industry",
    "P1454": "Legal form",
    "P414": "Stock exchange",
    "P463": "Member of",
}
# For people only public roles: no birth, family, residence, religion, accounts, images.
PUBLIC_ROLES: dict[str, str] = {
    "P31": "Instance of",
    "P39": "Position held",
    "P102": "Member of political party",
    "P108": "Employer",
    "P463": "Member of",
    "P106": "Occupation",
}
# Qualifiers kept on a statement: when a role or membership started and ended.
QUALIFIERS: dict[str, str] = {"P580": "from", "P582": "until"}

HEADER = "Wikidata statements (crowd-sourced, unverified)"
PEOPLE_NOTE = (
    "This item is a person. Korpus keeps only public roles from Wikidata; "
    "personal details are not stored."
)


def entity_url(qid: str) -> str:
    return ENTITY_URL.format(qid=qid)


# --- filtering (pure) --------------------------------------------------------------


def _value(snak: Any) -> dict[str, Any] | None:
    """A statement value in Korpus's own small form, or None when it is not kept."""
    if not isinstance(snak, dict) or snak.get("snaktype") != "value":
        return None  # "no value" and "unknown value" are not facts to render
    datavalue = snak.get("datavalue")
    if not isinstance(datavalue, dict):
        return None
    kind, value = datavalue.get("type"), datavalue.get("value")
    if kind == "wikibase-entityid" and isinstance(value, dict):
        qid = value.get("id")
        return {"type": "item", "id": qid} if isinstance(qid, str) and QID.fullmatch(qid) else None
    if kind == "time" and isinstance(value, dict) and isinstance(value.get("time"), str):
        precision = value.get("precision", 11)
        return {
            "type": "time",
            "time": value["time"][:40],
            "precision": precision if isinstance(precision, int) else 11,
        }
    if kind == "string" and isinstance(value, str):
        return {"type": "string", "value": value[:MAX_STRING]}
    if kind == "monolingualtext" and isinstance(value, dict) and isinstance(value.get("text"), str):
        return {"type": "text", "text": value["text"][:MAX_STRING]}
    if kind == "quantity" and isinstance(value, dict) and isinstance(value.get("amount"), str):
        unit = value.get("unit")
        unit_id = unit.rsplit("/", 1)[-1] if isinstance(unit, str) else ""
        return {
            "type": "quantity",
            "amount": value["amount"][:40],
            "unit": unit_id if QID.fullmatch(unit_id) else None,
        }
    return None


def _labels(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for lang in LANGUAGES:
        entry = raw.get(lang)
        if isinstance(entry, dict) and isinstance(entry.get("value"), str):
            out[lang] = entry["value"][:MAX_STRING]
    return out


def _aliases(raw: Any) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[str]] = {}
    for lang in LANGUAGES:
        entries = raw.get(lang)
        if isinstance(entries, list):
            values = [
                e["value"][:MAX_STRING]
                for e in entries
                if isinstance(e, dict) and isinstance(e.get("value"), str)
            ]
            if values:
                out[lang] = values[:MAX_ALIASES]
    return out


def _is_human(claims: Mapping[str, Any]) -> bool:
    for statement in claims.get("P31", []) or []:
        if isinstance(statement, dict):
            value = _value(statement.get("mainsnak"))
            if value and value.get("id") == HUMAN:
                return True
    return False


def filter_entity(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Only what Korpus keeps of a `wbgetentities` entity (OSINT_DESIGN.md §6)."""
    qid = raw.get("id")
    if not isinstance(qid, str) or not QID.fullmatch(qid):
        raise ProviderError("provider_response_invalid", "Wikidata returned no valid item ID.")
    claims = raw.get("claims") if isinstance(raw.get("claims"), dict) else {}
    human = _is_human(claims)
    allowed = PUBLIC_ROLES if human else ANY_ITEM
    statements: dict[str, list[dict[str, Any]]] = {}
    for pid in allowed:
        kept: list[dict[str, Any]] = []
        for statement in claims.get(pid, []) or []:
            if not isinstance(statement, dict) or statement.get("rank") == "deprecated":
                continue
            value = _value(statement.get("mainsnak"))
            if value is None:
                continue
            if pid == "P856" and not (
                value["type"] == "string" and re.match(r"https?://", value["value"])
            ):
                continue
            entry: dict[str, Any] = {"value": value}
            qualifiers = statement.get("qualifiers")
            if isinstance(qualifiers, dict):
                kept_q = {}
                for qpid in QUALIFIERS:
                    values = [_value(s) for s in qualifiers.get(qpid, []) or []]
                    times = [v for v in values if v and v["type"] == "time"]
                    if times:
                        kept_q[qpid] = times[:1]
                if kept_q:
                    entry["qualifiers"] = kept_q
            kept.append(entry)
            if len(kept) >= MAX_VALUES_PER_PROPERTY:
                break
        if kept:
            statements[pid] = kept
    revision = raw.get("lastrevid")
    modified = raw.get("modified")
    return {
        "id": qid,
        "lastrevid": revision if isinstance(revision, int) else None,
        "modified": modified[:40] if isinstance(modified, str) else None,
        "labels": _labels(raw.get("labels")),
        "descriptions": _labels(raw.get("descriptions")),
        "aliases": _aliases(raw.get("aliases")),
        "is_human": human,
        "statements": statements,
    }


def referenced_items(entity: Mapping[str, Any]) -> list[str]:
    """Item IDs the kept statements point to, in first-seen order."""
    seen: dict[str, None] = {}
    for entries in entity.get("statements", {}).values():
        for entry in entries:
            value = entry["value"]
            if value["type"] == "item":
                seen[value["id"]] = None
            elif value["type"] == "quantity" and value.get("unit"):
                seen[value["unit"]] = None
    seen.pop(entity.get("id", ""), None)
    return list(seen)


# --- rendering (pure) --------------------------------------------------------------


def _prefer(values: Mapping[str, Any], language: str) -> Any:
    for lang in (language, *LANGUAGES):
        if lang in values:
            return values[lang]
    return None


def format_time(value: Mapping[str, Any]) -> str:
    """`+1953-07-01T00:00:00Z` at day precision → `1953-07-01`; coarser precisions shorten."""
    raw = str(value.get("time", ""))
    bce = raw.startswith("-")
    date = raw.lstrip("+-").split("T", 1)[0]
    parts = (date.split("-") + ["00", "00"])[:3]
    year = parts[0].lstrip("0") or "0"
    precision = int(value.get("precision", 11))
    if precision >= 11 and parts[1] != "00" and parts[2] != "00":
        text = f"{year.zfill(4)}-{parts[1]}-{parts[2]}"
    elif precision >= 10 and parts[1] != "00":
        text = f"{year.zfill(4)}-{parts[1]}"
    elif precision >= 9:
        text = year
    elif precision == 8:
        text = f"{year}s"
    else:
        text = f"about {year}"
    return f"{text} BCE" if bce else text


def _format_value(value: Mapping[str, Any], item_labels: Mapping[str, Any], language: str) -> str:
    kind = value["type"]
    if kind == "item":
        label = _prefer(item_labels.get(value["id"], {}), language)
        return f"{label} ({value['id']})" if label else value["id"]
    if kind == "time":
        return format_time(value)
    if kind == "quantity":
        amount = value["amount"].lstrip("+")
        unit = value.get("unit")
        unit_label = _prefer(item_labels.get(unit, {}), language) if unit else None
        return f"{amount} {unit_label}" if unit_label else amount
    if kind == "text":
        return value["text"]
    return str(value.get("value", ""))


def render_entity(entity: Mapping[str, Any], item_labels: Mapping[str, Any], language: str) -> str:
    """Plain text that is indexed and cited. Starts by saying it is crowd-sourced."""
    qid = entity["id"]
    label = _prefer(entity.get("labels", {}), language) or qid
    lines = [HEADER, "", f"{label} ({qid})"]
    description = _prefer(entity.get("descriptions", {}), language)
    if description:
        lines.append(f"Description: {description}")
    aliases = _prefer(entity.get("aliases", {}), language)
    if aliases:
        lines.append(f"Also known as: {'; '.join(aliases)}")
    allowed = PUBLIC_ROLES if entity.get("is_human") else ANY_ITEM
    for pid, name in allowed.items():
        entries = entity.get("statements", {}).get(pid)
        if not entries:
            continue
        values = []
        for entry in entries:
            text = _format_value(entry["value"], item_labels, language)
            qualifiers = entry.get("qualifiers", {})
            span = [
                f"{QUALIFIERS[q]} {format_time(qualifiers[q][0])}"
                for q in QUALIFIERS
                if q in qualifiers
            ]
            values.append(f"{text} ({' '.join(span)})" if span else text)
        # The same value can appear in several statements (e.g. ownership at different
        # dates without qualifiers Korpus keeps); list it once.
        lines.append(f"{name}: {'; '.join(dict.fromkeys(values))}")
    if entity.get("is_human"):
        lines += ["", PEOPLE_NOTE]
    provenance = f"Retrieved from {entity_url(qid)}"
    if entity.get("lastrevid"):
        provenance += f", revision {entity['lastrevid']}"
    if entity.get("modified"):
        provenance += f", last edited {entity['modified']}"
    lines += ["", provenance + "."]
    return "\n".join(lines)


# --- adapter -----------------------------------------------------------------------


def _chunks(items: list[str], size: int) -> Iterable[list[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


class WikidataAdapter:
    name = "wikidata"
    version = "0.1"
    label = "Wikidata"
    retrieval_method = RetrievalMethod.WIKIDATA_API.value
    sends_to = "www.wikidata.org"

    def __init__(
        self, fetcher: SafeFetcher, limiter: ProviderLimiter, *, max_wait_s: float = 10.0
    ) -> None:
        self._fetcher = fetcher
        self._limiter = limiter
        self._max_wait_s = max_wait_s

    @property
    def adapter(self) -> str:
        return f"{self.name}/{self.version}"

    @property
    def limiter(self) -> ProviderLimiter:
        return self._limiter

    def cooling_down_for(self) -> float:
        return self._limiter.cooling_down_for()

    def _call(self, params: Mapping[str, str], max_wait_s: float) -> dict[str, Any]:
        url = f"{API}?{urlencode({**params, 'format': 'json'})}"
        started = time.monotonic()
        with self._limiter.slot(max_wait_s):
            try:
                result = self._fetcher.fetch(url, purpose="api", accept=JSON_ACCEPT)
            except JobError as error:
                provider_error = from_fetch_error(error, self.label)
                if provider_error.code == "provider_rate_limited":
                    self._limiter.cool_down(
                        retry_after_seconds(error.retry_after, DEFAULT_COOL_DOWN_S, MAX_COOL_DOWN_S)
                    )
                logger.info(
                    "provider call failed",
                    extra={
                        "provider": self.name,
                        "action": params.get("action"),
                        "error_code": provider_error.code,
                        "duration_ms": round((time.monotonic() - started) * 1000),
                    },
                )
                raise provider_error from error
        try:
            data = json.loads(result.body)
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderError(
                "provider_response_invalid", "Wikidata did not answer with JSON."
            ) from exc
        if not isinstance(data, dict):
            raise ProviderError("provider_response_invalid", "Unexpected answer from Wikidata.")
        error = data.get("error")
        if isinstance(error, dict):
            code = str(error.get("code", ""))
            info = str(error.get("info", ""))[:300]
            if code in ("maxlag", "ratelimited"):
                self._limiter.cool_down(DEFAULT_COOL_DOWN_S)
                raise ProviderError("provider_rate_limited", info, transient=True)
            if code == "no-such-entity":
                raise ProviderError("entity_not_found", "This Wikidata item does not exist.")
            raise ProviderError("provider_query_rejected", info or code)
        logger.info(
            "provider call completed",
            extra={
                "provider": self.name,
                "action": params.get("action"),
                "bytes": len(result.body),
                "duration_ms": round((time.monotonic() - started) * 1000),
            },
        )
        return data

    # --- search ----------------------------------------------------------------

    def search(self, query: str, params: Mapping[str, Any]) -> list[DiscoveredItem]:
        language = params.get("language", DEFAULT_LANGUAGE)
        data = self._call(
            {
                "action": "wbsearchentities",
                "search": query,
                "language": language,
                "uselang": language,
                "type": "item",
                "limit": str(SEARCH_LIMIT),
            },
            self._max_wait_s,
        )
        hits = data.get("search")
        if not isinstance(hits, list):
            raise ProviderError("provider_response_invalid", "Wikidata returned no result list.")
        items: list[DiscoveredItem] = []
        for hit in hits[:SEARCH_LIMIT]:
            if not isinstance(hit, dict):
                continue
            qid = hit.get("id")
            if not isinstance(qid, str) or not QID.fullmatch(qid):
                continue
            label = hit.get("label") if isinstance(hit.get("label"), str) else None
            details: dict[str, Any] = {"language": language}
            if isinstance(hit.get("description"), str):
                details["description"] = hit["description"][:MAX_STRING]
            match = hit.get("match")
            if isinstance(match, dict) and match.get("type") == "alias":
                text = match.get("text")
                if isinstance(text, str):
                    details["matched_alias"] = text[:MAX_STRING]
            items.append(
                DiscoveredItem(
                    external_id=qid,
                    url=entity_url(qid),
                    title=label[:MAX_STRING] if label else None,
                    details=details,
                )
            )
        return items

    def source_fields(self, item: DiscoveredItem) -> SourceFields:
        return SourceFields(
            source_type=SourceType.WIKIDATA_ENTITY.value,
            retrieval_method=self.retrieval_method,
            source_name=self.label,
        )

    # --- collect ---------------------------------------------------------------

    @staticmethod
    def _language_for(session: Session, source: Source) -> str:
        """The language the user searched in; labels are rendered in it when available."""
        if source.discovery_result_id is None:
            return DEFAULT_LANGUAGE
        result = session.get(DiscoveryResult, source.discovery_result_id)
        search = session.get(DiscoverySearch, result.search_id) if result else None
        language = (search.params or {}).get("language") if search else None
        return language if language in LANGUAGES else DEFAULT_LANGUAGE

    def fetch_entity(self, qid: str) -> dict[str, Any]:
        """The filtered entity plus `item_labels` for the items it refers to."""
        data = self._call(
            {
                "action": "wbgetentities",
                "ids": qid,
                "props": "info|labels|descriptions|aliases|claims",
                "languages": "|".join(LANGUAGES),
            },
            JOB_MAX_WAIT_S,
        )
        entities = data.get("entities")
        if not isinstance(entities, dict) or not entities:
            raise ProviderError("provider_response_invalid", "Wikidata returned no entity.")
        # A merged item is answered under its new ID; there is exactly one entity.
        raw = next(iter(entities.values()))
        if not isinstance(raw, dict) or "missing" in raw:
            raise ProviderError("entity_not_found", "This Wikidata item does not exist.")
        entity = filter_entity(raw)
        item_labels: dict[str, dict[str, str]] = {}
        for batch in _chunks(referenced_items(entity), LABEL_BATCH):
            labels = self._call(
                {
                    "action": "wbgetentities",
                    "ids": "|".join(batch),
                    "props": "labels",
                    "languages": "|".join(LANGUAGES),
                },
                JOB_MAX_WAIT_S,
            ).get("entities")
            if isinstance(labels, dict):
                for item_id, item in labels.items():
                    if QID.fullmatch(str(item_id)) and isinstance(item, dict):
                        found = _labels(item.get("labels"))
                        if found:
                            item_labels[item_id] = found
        entity["item_labels"] = item_labels
        return entity

    def collect(self, session: Session, source: Source) -> Collected:
        match = ENTITY_URL_RE.fullmatch(source.canonical_url or "")
        if match is None:
            raise ProviderError("no_url", "The source is not a Wikidata item URL.")
        qid = match.group(1)
        language = self._language_for(session, source)
        entity = self.fetch_entity(qid)
        text = render_entity(entity, entity["item_labels"], language)
        labels = entity.get("labels", {})
        title = _prefer(labels, language)
        title_language = next((lang for lang in (language, *LANGUAGES) if lang in labels), None)
        body = json.dumps(entity, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
        return Collected(
            body=body,
            content_type="application/json",
            extraction=Extraction(
                text=text,
                parser=self.adapter,
                title=title,
                site_name=self.label,
                language=title_language,
            ),
            final_url=entity_url(entity["id"]),
        )
