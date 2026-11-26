"""Recorded-shape Wikidata API answers (OSINT_DESIGN.md §1.2) and a mock API for tests.

The shapes follow real `wbsearchentities` and `wbgetentities` answers seen in the spike
and the live check; the values are trimmed. Tests never touch the real internet.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx2

from app.ingestion.fetcher import FetchLimits, SafeFetcher
from app.ingestion.robots import RobotsCache

API = "https://www.wikidata.org/w/api.php"
ROBOTS = "https://www.wikidata.org/robots.txt"
# The real file disallows /w/ and /wiki/Special: for every crawler.
ROBOTS_TXT = "User-agent: *\nAllow: /w/load.php?\nDisallow: /w/\nDisallow: /wiki/Special:\n"


def item(qid: str) -> dict[str, Any]:
    return {"entity-type": "item", "numeric-id": int(qid[1:]), "id": qid}


def statement(
    pid: str,
    value: Any,
    kind: str = "wikibase-entityid",
    rank: str = "normal",
    qualifiers: dict[str, Any] | None = None,
    snaktype: str = "value",
) -> dict[str, Any]:
    snak: dict[str, Any] = {"snaktype": snaktype, "property": pid}
    if snaktype == "value":
        snak["datavalue"] = {"value": value, "type": kind}
    out: dict[str, Any] = {"mainsnak": snak, "type": "statement", "rank": rank}
    if qualifiers:
        out["qualifiers"] = qualifiers
    return out


def time_value(time: str, precision: int = 11) -> dict[str, Any]:
    return {"time": time, "precision": precision, "timezone": 0, "calendarmodel": "Q1985727"}


def time_snak(pid: str, time: str, precision: int = 11) -> dict[str, Any]:
    return {
        "snaktype": "value",
        "property": pid,
        "datavalue": {"value": time_value(time, precision), "type": "time"},
    }


def labels(**values: str) -> dict[str, Any]:
    return {lang: {"language": lang, "value": v} for lang, v in values.items()}


BANK = {
    "type": "item",
    "id": "Q1906161",
    "lastrevid": 2569919298,
    "modified": "2026-11-15T18:48:57Z",
    "labels": labels(en="Bank Indonesia", id="Bank Indonesia"),
    "descriptions": labels(
        en="central bank of the Republic of Indonesia", id="bank sentral Indonesia"
    ),
    "aliases": {"id": [{"language": "id", "value": "Bank Sentral Republik Indonesia"}]},
    "claims": {
        "P31": [statement("P31", item("Q66344"))],
        "P17": [statement("P17", item("Q252"))],
        "P571": [statement("P571", time_value("+1953-07-01T00:00:00Z", 9), "time")],
        "P856": [
            statement("P856", "https://www.bi.go.id/", "string"),
            statement("P856", "not a url", "string"),
        ],
        # Not on the allowlist for any item: logo image, social media account.
        "P154": [statement("P154", "BI logo.svg", "commonsMedia")],
        "P2002": [statement("P2002", "bank_indonesia", "string")],
        # Deprecated and "unknown value" statements are not facts to render.
        "P159": [
            statement("P159", item("Q3630")),
            statement("P159", item("Q1555"), rank="deprecated"),
            statement("P159", None, snaktype="somevalue"),
        ],
    },
}

PERSON = {
    "type": "item",
    "id": "Q3318231",
    "lastrevid": 2571969170,
    "modified": "2026-11-19T10:13:56Z",
    "labels": labels(en="Joko Widodo", id="Joko Widodo"),
    "descriptions": labels(id="Presiden Indonesia ke-7 (2014–2024)"),
    "aliases": {"id": [{"language": "id", "value": "Jokowi"}]},
    "claims": {
        "P31": [statement("P31", item("Q5"))],
        "P39": [
            statement(
                "P39",
                item("Q11755916"),
                qualifiers={
                    "P580": [time_snak("P580", "+2014-10-20T00:00:00Z")],
                    "P582": [time_snak("P582", "+2024-10-20T00:00:00Z")],
                    "P1365": [
                        {
                            "snaktype": "value",
                            "property": "P1365",
                            "datavalue": {"value": item("Q29207"), "type": "wikibase-entityid"},
                        }
                    ],
                },
            )
        ],
        "P102": [statement("P102", item("Q1186306"))],
        # Personal details: never stored for people (OSINT_DESIGN.md §6).
        "P569": [statement("P569", time_value("+1961-06-21T00:00:00Z"), "time")],
        "P19": [statement("P19", item("Q7088"))],
        "P26": [statement("P26", item("Q16201224"))],
        "P40": [statement("P40", item("Q24006513"))],
        "P140": [statement("P140", item("Q432"))],
        "P2002": [statement("P2002", "jokowi", "string")],
        # Allowed for organizations, not for people.
        "P17": [statement("P17", item("Q252"))],
    },
}

ITEM_LABELS = {
    "Q66344": labels(en="central bank", id="bank pusat"),
    "Q252": labels(en="Indonesia", id="Indonesia"),
    "Q3630": labels(en="Jakarta", id="Jakarta"),
    "Q5": labels(en="human", id="manusia"),
    "Q11755916": labels(en="President of Indonesia", id="Presiden Indonesia"),
    "Q1186306": labels(en="Indonesian Democratic Party of Struggle"),
}

SEARCH_HITS = [
    {
        "id": "Q3318231",
        "label": "Joko Widodo",
        "description": "7th President of Indonesia",
        "match": {"type": "label", "language": "en", "text": "Joko Widodo"},
    },
    {
        "id": "Q108892779",
        "label": "Joko Widodo",
        "description": "Indonesian politician (born 1961 in Wonogiri)",
        "match": {"type": "label", "language": "en", "text": "Joko Widodo"},
    },
    {
        "id": "Q999",
        "label": "Jokowi effect",
        "description": "a term",
        "match": {"type": "alias", "language": "en", "text": "Jokowi"},
    },
    {"id": "not-a-qid", "label": "broken"},
    "not-a-dict",
]


def json_response(body: Any, status: int = 200, **headers: str) -> httpx2.Response:
    return httpx2.Response(
        status,
        headers={"content-type": "application/json; charset=utf-8", **headers},
        content=json.dumps(body).encode(),
    )


class WikidataApi:
    """A mock api.php. `override` maps an action to a response or a function of the
    request; everything else answers like Wikidata does."""

    def __init__(self, entities: dict[str, Any] | None = None) -> None:
        self.entities = {"Q1906161": BANK, "Q3318231": PERSON, **(entities or {})}
        self.requests: list[httpx2.Request] = []
        self.override: dict[str, httpx2.Response | Callable[[httpx2.Request], httpx2.Response]] = {}
        self.robots = httpx2.Response(
            200, headers={"content-type": "text/plain"}, content=ROBOTS_TXT.encode()
        )

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == ROBOTS:
            return self.robots
        if not url.startswith(API + "?"):
            return httpx2.Response(404)
        params = request.url.params
        action = params.get("action", "")
        if action in self.override:
            route = self.override[action]
            return route(request) if callable(route) else route
        if action == "wbsearchentities":
            return json_response(
                {"searchinfo": {"search": params["search"]}, "search": SEARCH_HITS, "success": 1}
            )
        if action == "wbgetentities":
            ids = params["ids"].split("|")
            if params.get("props") == "labels":
                return json_response(
                    {
                        "entities": {i: {"id": i, "labels": ITEM_LABELS.get(i, {})} for i in ids},
                        "success": 1,
                    }
                )
            found = {}
            for i in ids:
                if i in self.entities:
                    found[i] = self.entities[i]
                else:
                    return json_response(
                        {
                            "error": {
                                "code": "no-such-entity",
                                "info": f'Could not find an entity with the ID "{i}".',
                            }
                        }
                    )
            return json_response({"entities": found, "success": 1})
        return json_response({"error": {"code": "badvalue", "info": "Unrecognized value."}})

    def actions(self) -> list[str]:
        return [r.url.params.get("action", "") for r in self.requests if r.url.path == "/w/api.php"]


def wikidata_fetcher(api: WikidataApi, user_agent: str | None = None) -> SafeFetcher:
    extra = {"user_agent": user_agent} if user_agent else {}
    fetcher = SafeFetcher(
        FetchLimits(politeness_s=0),
        transport=httpx2.MockTransport(api),
        sleep=lambda _s: None,
        **extra,
    )
    fetcher.robots = RobotsCache(fetcher)
    return fetcher
