"""Wikidata adapter: allowlists, rendering, search parsing, error mapping (no database)."""

import json
import logging
from datetime import timedelta

import httpx2
import pytest

from app.core.logging import configure_logging
from app.discovery.contract import ProviderError, from_fetch_error
from app.discovery.limiter import ProviderLimiter
from app.discovery.providers.wikidata import (
    HEADER,
    PEOPLE_NOTE,
    WikidataAdapter,
    filter_entity,
    format_time,
    referenced_items,
    render_entity,
)
from app.ingestion.apis import is_documented_api
from app.jobs.queue import JobError
from tests.wikidata_mock import (
    BANK,
    ITEM_LABELS,
    PERSON,
    WikidataApi,
    json_response,
    statement,
    wikidata_fetcher,
)

PERSONAL = ("P569", "P19", "P26", "P40", "P140", "P2002")


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def adapter_for(api: WikidataApi, **kw: object) -> WikidataAdapter:
    clock = FakeClock()
    limiter = ProviderLimiter("Wikidata", 1.0, clock=clock, sleep=clock.sleep)
    return WikidataAdapter(wikidata_fetcher(api, **kw), limiter)  # type: ignore[arg-type]


def labels_of(*qids: str) -> dict:
    return {q: {lang: v["value"] for lang, v in ITEM_LABELS[q].items()} for q in qids}


# --- filtering ---------------------------------------------------------------------


def test_people_keep_public_roles_only() -> None:
    entity = filter_entity(PERSON)
    assert entity["is_human"] is True
    assert set(entity["statements"]) == {"P31", "P39", "P102"}
    serialized = json.dumps(entity)
    for pid in PERSONAL + ("P17",):
        assert pid not in serialized
    # Only the start and end of a role are kept as qualifiers.
    role = entity["statements"]["P39"][0]
    assert set(role["qualifiers"]) == {"P580", "P582"}
    assert "Q29207" not in serialized  # the P1365 ("replaces") qualifier's value


def test_items_keep_the_allowlist_and_drop_the_rest() -> None:
    entity = filter_entity(BANK)
    assert entity["is_human"] is False
    assert set(entity["statements"]) == {"P31", "P17", "P571", "P856", "P159"}
    assert [e["value"]["value"] for e in entity["statements"]["P856"]] == ["https://www.bi.go.id/"]
    # Deprecated and "unknown value" statements are dropped.
    assert [e["value"]["id"] for e in entity["statements"]["P159"]] == ["Q3630"]
    assert entity["lastrevid"] == 2569919298
    assert entity["labels"] == {"id": "Bank Indonesia", "en": "Bank Indonesia"}


def test_labels_outside_the_two_languages_are_dropped() -> None:
    raw = dict(
        BANK,
        labels={
            "fr": {"language": "fr", "value": "Banque d'Indonésie"},
            "en": {"language": "en", "value": "Bank Indonesia"},
        },
    )
    assert filter_entity(raw)["labels"] == {"en": "Bank Indonesia"}


def test_values_per_property_are_capped() -> None:
    raw = dict(BANK, claims={"P355": [statement("P355", {"id": f"Q{n}"}) for n in range(1, 60)]})
    assert len(filter_entity(raw)["statements"]["P355"]) == 25


def test_invalid_entity_id_is_rejected() -> None:
    with pytest.raises(ProviderError) as exc:
        filter_entity({"id": "P31"})
    assert exc.value.code == "provider_response_invalid"


def test_referenced_items_exclude_the_entity_itself() -> None:
    raw = dict(
        BANK,
        claims={
            "P749": [statement("P749", {"id": "Q1906161"})],
            "P17": [statement("P17", {"id": "Q252"})],
        },
    )
    assert referenced_items(filter_entity(raw)) == ["Q252"]


# --- rendering ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("time", "precision", "expected"),
    [
        ("+1953-07-01T00:00:00Z", 11, "1953-07-01"),
        ("+1953-07-00T00:00:00Z", 11, "1953-07"),
        ("+1953-07-01T00:00:00Z", 10, "1953-07"),
        ("+1953-01-01T00:00:00Z", 9, "1953"),
        ("+1950-01-01T00:00:00Z", 8, "1950s"),
        ("+1500-00-00T00:00:00Z", 7, "about 1500"),
        ("-0500-00-00T00:00:00Z", 9, "500 BCE"),
    ],
)
def test_format_time(time: str, precision: int, expected: str) -> None:
    assert format_time({"time": time, "precision": precision}) == expected


def test_render_says_it_is_unverified_and_cites_the_revision() -> None:
    entity = filter_entity(BANK)
    text = render_entity(entity, labels_of("Q66344", "Q252", "Q3630"), "id")
    lines = text.splitlines()
    assert lines[0] == HEADER
    assert "Bank Indonesia (Q1906161)" in lines
    assert "Description: bank sentral Indonesia" in lines
    assert "Instance of: bank pusat (Q66344)" in lines
    assert "Inception: 1953" in lines
    assert "Official website: https://www.bi.go.id/" in lines
    assert lines[-1] == (
        "Retrieved from https://www.wikidata.org/wiki/Q1906161, revision 2569919298,"
        " last edited 2026-11-15T18:48:57Z."
    )
    assert PEOPLE_NOTE not in text


def test_render_falls_back_to_the_other_language_and_to_ids() -> None:
    entity = filter_entity(BANK)
    text = render_entity(entity, {"Q66344": {"en": "central bank"}}, "id")
    assert "Instance of: central bank (Q66344)" in text
    assert "Country: Q252" in text  # no label fetched


def test_render_person_with_role_dates_and_note() -> None:
    entity = filter_entity(PERSON)
    text = render_entity(entity, labels_of("Q5", "Q11755916", "Q1186306"), "en")
    assert (
        "Position held: President of Indonesia (Q11755916) (from 2014-10-20 until 2024-10-20)"
        in text
    )
    assert "Member of political party: Indonesian Democratic Party of Struggle (Q1186306)" in text
    assert PEOPLE_NOTE in text
    assert "1961" not in text  # birth date never rendered


def test_render_lists_a_repeated_value_once() -> None:
    owner = statement("P127", {"id": "Q252"})
    entity = filter_entity(dict(BANK, claims={"P127": [owner, owner, owner]}))
    assert "Owned by: Indonesia (Q252)\n" in render_entity(entity, labels_of("Q252"), "en")


# --- search and collection over the mock API ---------------------------------------


def test_search_parses_hits_and_skips_invalid_ones() -> None:
    api = WikidataApi()
    items = adapter_for(api).search("Joko Widodo", {"language": "en"})
    assert [i.external_id for i in items] == ["Q3318231", "Q108892779", "Q999"]
    assert items[0].url == "https://www.wikidata.org/wiki/Q3318231"
    assert items[0].details == {"language": "en", "description": "7th President of Indonesia"}
    assert items[2].details["matched_alias"] == "Jokowi"
    request = api.requests[-1]
    assert request.url.params["search"] == "Joko Widodo"
    assert request.url.params["language"] == "en"
    assert "maxlag" not in request.url.params  # refused every read in the spike
    assert request.headers["accept"] == "application/json"


def test_robots_txt_does_not_block_the_documented_api_but_still_blocks_pages() -> None:
    api = WikidataApi()
    adapter = adapter_for(api)
    assert adapter.search("Bank Indonesia", {"language": "id"})  # /w/ is disallowed
    fetcher = wikidata_fetcher(api)
    with pytest.raises(JobError) as exc:
        fetcher.fetch("https://www.wikidata.org/wiki/Special:Search?search=x", purpose="page")
    assert exc.value.code == "blocked_by_robots"
    with pytest.raises(JobError) as exc:  # the exemption is for `api` fetches only
        fetcher.fetch("https://www.wikidata.org/w/api.php?action=query", purpose="page")
    assert exc.value.code == "blocked_by_robots"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.wikidata.org/w/api.php?action=wbsearchentities", True),
        ("https://WWW.WIKIDATA.ORG/w/api.php", True),
        ("http://www.wikidata.org/w/api.php", False),
        ("https://www.wikidata.org/w/index.php", False),
        ("https://www.wikidata.org/w/api.php/extra", False),
        ("https://wikidata.org.evil.example/w/api.php", False),
        ("https://www.wikidata.org:8443/w/api.php", False),
    ],
)
def test_documented_api_match_is_exact(url: str, expected: bool) -> None:
    assert is_documented_api(url) is expected


def test_user_agent_carries_the_configured_contact() -> None:
    api = WikidataApi()
    adapter_for(
        api, user_agent="Korpus/0.1 (local investigative research tool; ops@example.org)"
    ).search("x y", {"language": "id"})
    assert api.requests[-1].headers["user-agent"].endswith("; ops@example.org)")


def test_fetch_entity_filters_and_fetches_labels_in_one_batch() -> None:
    api = WikidataApi()
    entity = adapter_for(api).fetch_entity("Q1906161")
    assert api.actions() == ["wbgetentities", "wbgetentities"]
    assert api.requests[-1].url.params["props"] == "labels"
    assert set(api.requests[-1].url.params["ids"].split("|")) == {"Q66344", "Q252", "Q3630"}
    assert entity["item_labels"]["Q252"] == {"en": "Indonesia", "id": "Indonesia"}
    assert "P2002" not in json.dumps(entity)


def test_labels_are_fetched_in_batches_of_fifty() -> None:
    claims = {
        "P355": [statement("P355", {"id": f"Q{n}"}) for n in range(100, 125)],
        "P463": [statement("P463", {"id": f"Q{n}"}) for n in range(200, 225)],
        "P452": [statement("P452", {"id": f"Q{n}"}) for n in range(300, 310)],
    }
    api = WikidataApi({"Q42": dict(BANK, id="Q42", claims=claims)})
    adapter_for(api).fetch_entity("Q42")
    sizes = [
        len(r.url.params["ids"].split("|"))
        for r in api.requests
        if r.url.params.get("props") == "labels"
    ]
    assert sizes == [50, 10]


def test_missing_entity() -> None:
    with pytest.raises(ProviderError) as exc:
        adapter_for(WikidataApi()).fetch_entity("Q77777")
    assert exc.value.code == "entity_not_found"
    assert not exc.value.transient


def test_http_429_cools_down_with_retry_after() -> None:
    api = WikidataApi()
    api.override["wbsearchentities"] = httpx2.Response(
        429, headers={"retry-after": "2", "content-type": "text/plain"}, content=b"slow down"
    )
    adapter = adapter_for(api)
    with pytest.raises(ProviderError) as exc:
        adapter.search("Pertamina", {"language": "id"})
    assert exc.value.code == "provider_rate_limited"
    assert exc.value.transient
    assert adapter.cooling_down_for() == pytest.approx(2.0)


@pytest.mark.parametrize(
    ("error", "code", "transient"),
    [
        (
            {"code": "maxlag", "info": "Waiting for wdqs1017: 8.6 seconds lagged."},
            "provider_rate_limited",
            True,
        ),
        (
            {"code": "badvalue", "info": "Unrecognized value for parameter."},
            "provider_query_rejected",
            False,
        ),
    ],
)
def test_api_errors_arrive_with_status_200(error: dict, code: str, transient: bool) -> None:
    api = WikidataApi()
    api.override["wbsearchentities"] = json_response({"error": error})
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("Pertamina", {"language": "id"})
    assert (exc.value.code, exc.value.transient) == (code, transient)
    assert exc.value.detail == error["info"]


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (
            httpx2.Response(200, headers={"content-type": "application/json"}, content=b"{oops"),
            "provider_response_invalid",
        ),
        (json_response(["a", "list"]), "provider_response_invalid"),
        (json_response({"search": "not a list"}), "provider_response_invalid"),
        (
            httpx2.Response(200, headers={"content-type": "text/html"}, content=b"<html>"),
            "unsupported_content_type",
        ),
        (httpx2.Response(502), "provider_unavailable"),
    ],
)
def test_malformed_answers(response: httpx2.Response, code: str) -> None:
    api = WikidataApi()
    api.override["wbsearchentities"] = response
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("Pertamina", {"language": "id"})
    assert exc.value.code == code


def test_connection_failure_is_transient() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    api = WikidataApi()
    api.override["wbsearchentities"] = refuse
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("Pertamina", {"language": "id"})
    assert (exc.value.code, exc.value.transient) == ("provider_unavailable", True)


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def test_logs_never_contain_the_query() -> None:
    """With the application's logging (HTTP client loggers quieted, FETCH_POLICY §10)."""
    configure_logging("DEBUG")
    collect = _Collect()
    logging.getLogger().addHandler(collect)
    adapter_for(WikidataApi()).search("Rahasia Penyelidikan", {"language": "id"})
    assert any(r.name == "korpus.discovery" for r in collect.records)
    for record in collect.records:
        assert "Rahasia" not in record.getMessage()
        assert "Rahasia" not in json.dumps(record.__dict__, default=str)


def test_from_fetch_error_keeps_policy_codes() -> None:
    error = from_fetch_error(JobError("blocked_by_robots", "disallowed"), "Wikidata")
    assert (error.code, error.transient) == ("blocked_by_robots", False)
    limited = from_fetch_error(
        JobError("http_429", "", transient=True, retry_after=timedelta(seconds=3)), "Wikidata"
    )
    assert limited.retry_after == timedelta(seconds=3)
