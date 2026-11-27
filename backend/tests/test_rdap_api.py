"""RDAP end to end: API → search log → add to case → fetch_source with the RDAP collector,
and the providers endpoint (mocked rdap.org and registries, real test database)."""

import json
import uuid
from collections.abc import Callable, Iterator

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import CLIENT_HEADER
from app.discovery.limiter import ProviderLimiter
from app.discovery.models import DiscoverySearch
from app.discovery.providers.rdap import HEADER, RdapAdapter
from app.discovery.providers.wikidata import WikidataAdapter
from app.discovery.registry import ProviderRegistry
from app.ingestion.handlers import FetchSourceHandler
from app.jobs.worker import Worker
from app.main import create_app
from app.sources.models import Document, Source
from app.storage.blobs import LocalBlobStore
from tests.conftest import BASE_URL
from tests.factories import make_case
from tests.rdap_mock import REGISTRY_DOMAIN, RdapApi, rdap_fetcher
from tests.wikidata_mock import WikidataApi, json_response


class Both:
    """One transport for both providers' hosts."""

    def __init__(self) -> None:
        self.rdap, self.wikidata = RdapApi(), WikidataApi()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        host = request.url.host
        return (self.wikidata if host == "www.wikidata.org" else self.rdap)(request)


@pytest.fixture
def apis() -> Both:
    return Both()


@pytest.fixture
def registry(apis: Both) -> ProviderRegistry:
    fetcher = rdap_fetcher(apis)
    quick = {"sleep": lambda _s: None}
    return ProviderRegistry(
        [
            WikidataAdapter(fetcher, ProviderLimiter("Wikidata", 0.0, **quick), max_wait_s=1.0),
            RdapAdapter(fetcher, ProviderLimiter("RDAP", 0.0, **quick), max_wait_s=1.0),
        ]
    )


@pytest.fixture
def client(
    db_settings: Settings, clean_db: object, registry: ProviderRegistry
) -> Iterator[TestClient]:
    app = create_app(db_settings)
    app.state.providers = registry
    with TestClient(app, base_url=BASE_URL, headers={CLIENT_HEADER: "test"}) as c:
        yield c


@pytest.fixture
def run_jobs(
    registry: ProviderRegistry,
    apis: Both,
    session_factory: sessionmaker[Session],
    blobs: LocalBlobStore,
) -> Callable[[], None]:
    handler = FetchSourceHandler(rdap_fetcher(apis), blobs, registry.collectors())
    worker = Worker(session_factory, {"fetch_source": handler}, threads=0)

    def run() -> None:
        while worker.run_once():
            pass

    return run


def lookup(client: TestClient, case_id: uuid.UUID, query: str) -> dict:
    response = client.post(
        f"/api/cases/{case_id}/discovery/searches", json={"provider": "rdap", "query": query}
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_domain_lookup_is_stored_with_its_result(client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    body = lookup(client, case.id, "https://www.kompas.co.id/read/berita")
    assert (body["status"], body["adapter"], body["result_count"]) == ("succeeded", "rdap/0.1", 1)
    assert body["query"] == "https://www.kompas.co.id/read/berita"  # kept locally as typed
    [result] = body["results"]
    assert result["external_id"] == "kompas.co.id"
    assert result["url"] == "https://rdap.org/domain/kompas.co.id"
    assert result["details"] == {
        "kind": "domain",
        "registrar": "PT Jetcoms Netindo",
        "nameservers": 2,
        "registration": "1998-01-01",
        "expiration": "2029-09-01",
    }


def test_not_found_is_a_successful_search_without_results(
    client: TestClient, db_session: Session
) -> None:
    body = lookup(client, make_case(db_session).id, "tidak-ada.example")
    assert (body["status"], body["result_count"], body["results"]) == ("succeeded", 0, [])


@pytest.mark.parametrize("query", ["127.0.0.1", "10.0.0.8", "169.254.169.254", "localhost", "a..b"])
def test_private_or_invalid_targets_are_refused_before_sending(
    client: TestClient, db_session: Session, apis: Both, query: str
) -> None:
    case = make_case(db_session)
    response = client.post(
        f"/api/cases/{case.id}/discovery/searches", json={"provider": "rdap", "query": query}
    )
    assert response.status_code == 422
    assert apis.rdap.requests == []
    assert db_session.scalar(select(DiscoverySearch.id)) is None


def test_rdap_params_are_strict(client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    response = client.post(
        f"/api/cases/{case.id}/discovery/searches",
        json={"provider": "rdap", "query": "kompas.co.id", "params": {"language": "id"}},
    )
    assert response.status_code == 422


def test_add_collects_a_record_without_contact_details(
    client: TestClient, db_session: Session, run_jobs: Callable[[], None], blobs: LocalBlobStore
) -> None:
    case = make_case(db_session)
    found = lookup(client, case.id, "kompas.co.id")
    added = client.post(f"/api/discovery/results/{found['results'][0]['id']}/add")
    assert added.status_code == 202, added.text
    source = added.json()["source"]
    assert (source["source_type"], source["retrieval_method"], source["adapter"]) == (
        "rdap_record",
        "rdap",
        "rdap/0.1",
    )
    assert source["found_via"]["query"] == "kompas.co.id"

    run_jobs()
    detail = client.get(f"/api/sources/{source['id']}").json()
    assert detail["status"] == "captured"
    assert detail["final_url"] == REGISTRY_DOMAIN
    assert detail["title"] == "kompas.co.id"  # from the search result
    [document] = detail["documents"]
    assert (document["parser"], document["content_type"]) == ("rdap/0.1", "application/json")
    text = client.get(f"/api/documents/{document['id']}/text").json()["text"]
    assert text.startswith(HEADER)
    assert "Registrar: PT Jetcoms Netindo" in text
    stored = db_session.get(Document, uuid.UUID(document["id"]))
    assert stored is not None
    with blobs.open(stored.storage_key) as fh:
        capture = fh.read().decode()
    assert json.loads(capture)["served_by"] == REGISTRY_DOMAIN
    for dropped in ("@", "+62", "Budi", "Jl. Contoh", "IGNORE"):
        assert dropped not in capture and dropped not in text


def test_the_subdomain_and_the_domain_are_one_source(
    client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)
    first = lookup(client, case.id, "www.kompas.co.id")
    second = lookup(client, case.id, "kompas.co.id")
    one = client.post(f"/api/discovery/results/{first['results'][0]['id']}/add")
    two = client.post(f"/api/discovery/results/{second['results'][0]['id']}/add")
    assert (one.status_code, two.status_code) == (202, 200)
    assert two.json()["source"]["id"] == one.json()["source"]["id"]
    assert len(db_session.scalars(select(Source)).all()) == 1


def test_providers_report_their_collection_log(
    client: TestClient, db_session: Session, apis: Both
) -> None:
    case = make_case(db_session)
    lookup(client, case.id, "kompas.co.id")
    apis.wikidata.override["wbsearchentities"] = json_response(
        {"error": {"code": "maxlag", "info": "lagged"}}
    )
    client.post(
        f"/api/cases/{case.id}/discovery/searches",
        json={"provider": "wikidata", "query": "Pertamina"},
    )
    items = {p["name"]: p for p in client.get("/api/discovery/providers").json()["items"]}
    assert set(items) == {"wikidata", "rdap"}
    assert items["rdap"]["sends_to"] == "rdap.org"
    assert (items["rdap"]["searches"], items["rdap"]["last_error_code"]) == (1, None)
    assert items["rdap"]["last_success_at"] is not None
    assert items["wikidata"]["searches"] == 1
    assert items["wikidata"]["last_success_at"] is None
    assert items["wikidata"]["last_error_code"] == "provider_rate_limited"
