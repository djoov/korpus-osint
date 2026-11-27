"""RDAP adapter: target validation, filtering, rendering, lookup (OSINT_DESIGN.md §7, §13)."""

import json

import httpx2
import pytest

from app.discovery.contract import ProviderError
from app.discovery.limiter import ProviderLimiter
from app.discovery.providers.rdap import (
    HEADER,
    InvalidTarget,
    RdapAdapter,
    filter_record,
    parse_target,
    render_record,
)
from tests.rdap_mock import DOMAIN, NETWORK, REGISTRY_DOMAIN, RdapApi, rdap_fetcher, rdap_json


def adapter_for(api: RdapApi) -> RdapAdapter:
    return RdapAdapter(rdap_fetcher(api), ProviderLimiter("RDAP", 0.0, sleep=lambda _s: None))


# --- the target: what may become part of an outbound URL -----------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("kompas.co.id", ("domain", "kompas.co.id")),
        ("  KOMPAS.co.id.  ", ("domain", "kompas.co.id")),
        ("https://www.kompas.co.id/read/2026/berita?x=1#top", ("domain", "www.kompas.co.id")),
        ("www.kompas.co.id:443", ("domain", "www.kompas.co.id")),
        ("bücher.de", ("domain", "xn--bcher-kva.de")),
        ("8.8.8.8", ("ip", "8.8.8.8")),
        ("2001:4860:4860:0::8888", ("ip", "2001:4860:4860::8888")),
        ("http://[2001:4860:4860::8888]/", ("ip", "2001:4860:4860::8888")),
    ],
)
def test_targets_are_normalized(text: str, expected: tuple[str, str]) -> None:
    assert parse_target(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "localhost",
        "example",  # no dot
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "::1",
        "fe80::1",
        "evil.com/../../ip/10.0.0.1",  # only the host is used; this host is fine...
        "a..b.com",
        "-bad.com",
        "bad-.com",
        "exa mple.com",
        "1.2.3",  # all-numeric last label
        "x" * 64 + ".com",
        "",
    ],
)
def test_invalid_or_private_targets_are_refused(text: str) -> None:
    if text == "evil.com/../../ip/10.0.0.1":
        # The path is dropped: the lookup is for evil.com, never for a private address.
        assert parse_target(text) == ("domain", "evil.com")
        return
    with pytest.raises(InvalidTarget):
        parse_target(text)


# --- filtering and rendering --------------------------------------------------------


def test_domain_keeps_registration_facts_and_drops_every_contact() -> None:
    record = filter_record(DOMAIN, "domain")
    assert record == {
        "kind": "domain",
        "name": "kompas.co.id",
        "handle": "96731_DOMAIN_ID-ID",
        "status": ["active"],
        "events": {
            "registration": "1998-01-01",
            "expiration": "2029-09-01",
            "last changed": "2024-09-01",
        },
        "nameservers": ["ns-434.awsdns-54.com", "ns-746.awsdns-29.net"],
        "dnssec": False,
        "registrar": {"name": "PT Jetcoms Netindo", "iana_id": "1"},
    }
    stored = json.dumps(record)
    for dropped in (
        "@",
        "+62",
        "Jl. Contoh",
        "Budi",
        "Abuse",
        "IGNORE",
        "Terms of Use",
        "2026-11-26",
    ):
        assert dropped not in stored


def test_network_keeps_the_holding_organization_and_its_country_only() -> None:
    record = filter_record(NETWORK, "ip")
    assert record["range"] == "8.8.8.0 – 8.8.8.255"
    assert record["holder"] == {"name": "Google LLC", "country": "United States"}
    assert record["events"] == {"registration": "2023-12-28", "last changed": "2023-12-28"}
    stored = json.dumps(record)
    for dropped in ("Amphitheatre", "94043", "Abuse", "@"):
        assert dropped not in stored


def test_an_individual_holder_is_not_kept() -> None:
    person = json.loads(json.dumps(NETWORK))
    person["entities"][0]["vcardArray"][1][-1] = ["kind", {}, "text", "individual"]
    assert "holder" not in filter_record(person, "ip")


def test_wrong_or_empty_objects_are_rejected() -> None:
    with pytest.raises(ProviderError) as exc:
        filter_record(NETWORK, "domain")
    assert exc.value.code == "provider_response_invalid"
    with pytest.raises(ProviderError):
        filter_record({"objectClassName": "ip network"}, "ip")


def test_rendering_says_what_it_is_and_where_it_came_from() -> None:
    text = render_record(filter_record(DOMAIN, "domain"), REGISTRY_DOMAIN, "www.kompas.co.id")
    lines = text.splitlines()
    assert lines[0] == HEADER
    assert "Domain: kompas.co.id" in lines
    assert "Registrar: PT Jetcoms Netindo (IANA registrar ID 1)" in lines
    assert "Registered: 1998-01-01" in lines and "Expires: 2029-09-01" in lines
    assert "Name servers: ns-434.awsdns-54.com, ns-746.awsdns-29.net" in lines
    assert "DNSSEC: not signed" in lines
    assert "Looked up as: www.kompas.co.id" in lines
    assert lines[-1].startswith(f"Retrieved from {REGISTRY_DOMAIN} via rdap.org.")


# --- lookup over the mock -------------------------------------------------------------


def test_lookup_follows_the_redirect_to_the_registry() -> None:
    api = RdapApi()
    [item] = adapter_for(api).search("kompas.co.id", {})
    assert item.external_id == "kompas.co.id"
    assert item.url == "https://rdap.org/domain/kompas.co.id"
    assert item.details["registrar"] == "PT Jetcoms Netindo"
    assert item.details["registration"] == "1998-01-01"
    assert api.urls() == ["https://rdap.org/domain/kompas.co.id", REGISTRY_DOMAIN]
    assert "rdap+json" in api.requests[-1].headers["accept"]


def test_a_subdomain_falls_back_to_the_registered_domain() -> None:
    api = RdapApi()
    [item] = adapter_for(api).search("https://www.kompas.co.id/read/berita", {})
    assert item.url == "https://rdap.org/domain/kompas.co.id"  # same source as the bare domain
    assert api.urls()[0] == "https://rdap.org/domain/www.kompas.co.id"
    assert "berita" not in " ".join(api.urls())  # the path never leaves the machine


def test_fallback_stops_at_two_labels() -> None:
    api = RdapApi()
    assert adapter_for(api).search("a.b.c.unknown.example", {}) == []
    assert api.urls() == [
        "https://rdap.org/domain/a.b.c.unknown.example",
        "https://rdap.org/domain/b.c.unknown.example",
        "https://rdap.org/domain/c.unknown.example",
    ]


def test_an_ip_lookup() -> None:
    [item] = adapter_for(RdapApi()).search("8.8.8.8", {})
    assert (item.external_id, item.details["holder"]) == ("8.8.8.0 – 8.8.8.255", "Google LLC")


def test_rate_limit_and_errors() -> None:
    api = RdapApi()
    api.override["https://rdap.org/domain/kompas.co.id"] = httpx2.Response(
        429, headers={"retry-after": "30"}
    )
    adapter = adapter_for(api)
    with pytest.raises(ProviderError) as exc:
        adapter.search("kompas.co.id", {})
    assert (exc.value.code, exc.value.transient) == ("provider_rate_limited", True)
    assert adapter.cooling_down_for() == pytest.approx(30, abs=1)

    api = RdapApi()
    api.override["https://rdap.org/domain/kompas.co.id"] = rdap_json(["not", "an", "object"])
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("kompas.co.id", {})
    assert exc.value.code == "provider_response_invalid"


def test_a_redirect_to_a_private_address_is_refused() -> None:
    api = RdapApi()
    api.override["https://rdap.org/domain/kompas.co.id"] = httpx2.Response(
        302, headers={"location": "http://127.0.0.1/rdap/domain/kompas.co.id"}
    )
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("kompas.co.id", {})
    assert exc.value.code == "url_not_allowed"


def test_an_invalid_target_is_rejected_before_any_request() -> None:
    api = RdapApi()
    with pytest.raises(ProviderError) as exc:
        adapter_for(api).search("10.1.2.3", {})
    assert exc.value.code == "provider_query_rejected"
    assert api.requests == []
