"""Discovery end to end: API → search log → add to case → fetch_source with the Wikidata
collector → document → index job (mocked Wikidata, real test database)."""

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
from app.discovery.models import DiscoveryResult, DiscoverySearch
from app.discovery.providers.wikidata import HEADER, WikidataAdapter
from app.discovery.registry import ProviderRegistry
from app.ingestion.handlers import FetchSourceHandler
from app.jobs.models import IngestionJob
from app.jobs.worker import Worker
from app.main import create_app
from app.sources.models import Document, Source
from app.storage.blobs import LocalBlobStore
from tests.conftest import BASE_URL
from tests.factories import make_case
from tests.wikidata_mock import WikidataApi, json_response, wikidata_fetcher

BANK_URL = "https://www.wikidata.org/wiki/Q1906161"


@pytest.fixture
def api() -> WikidataApi:
    return WikidataApi()


@pytest.fixture
def registry(api: WikidataApi) -> ProviderRegistry:
    limiter = ProviderLimiter("Wikidata", 0.0, sleep=lambda _s: None)
    return ProviderRegistry([WikidataAdapter(wikidata_fetcher(api), limiter, max_wait_s=1.0)])


@pytest.fixture
def client(
    db_settings: Settings, clean_db: object, registry: ProviderRegistry
) -> Iterator[TestClient]:
    app = create_app(db_settings)
    app.state.providers = registry  # the mocked Wikidata instead of the real one
    with TestClient(app, base_url=BASE_URL, headers={CLIENT_HEADER: "test"}) as c:
        yield c


@pytest.fixture
def run_jobs(
    registry: ProviderRegistry,
    api: WikidataApi,
    session_factory: sessionmaker[Session],
    blobs: LocalBlobStore,
) -> Callable[[], int]:
    handler = FetchSourceHandler(wikidata_fetcher(api), blobs, registry.collectors())
    worker = Worker(session_factory, {"fetch_source": handler}, threads=0)

    def run() -> int:
        n = 0
        while worker.run_once():
            n += 1
        return n

    return run


def search(client: TestClient, case_id: uuid.UUID, query: str = "Bank Indonesia", **kw) -> dict:
    response = client.post(
        f"/api/cases/{case_id}/discovery/searches",
        json={"provider": "wikidata", "query": query, **kw},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_providers_say_where_queries_go(client: TestClient) -> None:
    body = client.get("/api/discovery/providers").json()
    assert body["items"] == [
        {
            "name": "wikidata",
            "label": "Wikidata",
            "adapter": "wikidata/0.1",
            "sends_to": "www.wikidata.org",
            "cooling_down_s": 0.0,
            # The collection log of an unused provider (5B; tests/test_rdap_api.py has more).
            "searches": 0,
            "last_success_at": None,
            "last_failure_at": None,
            "last_error_code": None,
        }
    ]


def test_search_is_stored_with_its_results(client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    body = search(client, case.id, "  Joko   Widodo ", params={"language": "en"})
    assert body["status"] == "succeeded"
    assert body["query"] == "Joko Widodo"  # whitespace normalized
    assert body["params"] == {"language": "en"}
    assert body["adapter"] == "wikidata/0.1"
    assert body["result_count"] == 3
    assert [r["external_id"] for r in body["results"]] == ["Q3318231", "Q108892779", "Q999"]
    assert [r["rank"] for r in body["results"]] == [1, 2, 3]
    assert body["results"][0]["details"]["description"] == "7th President of Indonesia"
    assert all(r["source_id"] is None for r in body["results"])
    assert body["started_at"] and body["finished_at"]

    again = client.get(f"/api/discovery/searches/{body['id']}").json()
    assert again == body
    listed = client.get(f"/api/cases/{case.id}/discovery/searches").json()
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == body["id"]
    assert "results" not in listed["items"][0]


def test_searches_are_listed_newest_first_and_filtered(
    client: TestClient, db_session: Session
) -> None:
    case = make_case(db_session)
    first = search(client, case.id, "first query")
    second = search(client, case.id, "second query")
    listed = client.get(f"/api/cases/{case.id}/discovery/searches?provider=wikidata").json()
    assert [s["id"] for s in listed["items"]] == [second["id"], first["id"]]
    other = client.get(f"/api/cases/{case.id}/discovery/searches?provider=gdelt").json()
    assert other["total"] == 0


def test_provider_failure_is_recorded_and_isolated(
    client: TestClient, db_session: Session, api: WikidataApi
) -> None:
    case = make_case(db_session)
    api.override["wbsearchentities"] = json_response(
        {"error": {"code": "maxlag", "info": "Waiting for a lagged server."}}
    )
    body = search(client, case.id)
    assert body["status"] == "failed"
    assert body["error_code"] == "provider_rate_limited"
    assert body["error_detail"] == "Waiting for a lagged server."
    assert body["results"] == []
    # The rest of the case keeps working.
    assert client.get(f"/api/cases/{case.id}/sources").status_code == 200
    added = client.post(f"/api/cases/{case.id}/sources", json={"url": "https://example.org/a"})
    assert added.status_code == 202


def test_unreachable_provider(client: TestClient, db_session: Session, api: WikidataApi) -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    api.override["wbsearchentities"] = refuse
    body = search(client, make_case(db_session).id)
    assert (body["status"], body["error_code"]) == ("failed", "provider_unavailable")


@pytest.mark.parametrize(
    "payload",
    [
        {"provider": "wikidata", "query": "x"},
        {"provider": "wikidata", "query": "   "},
        {"provider": "wikidata", "query": "a" * 301},
        {"provider": "wikidata", "query": "ok query", "params": {"language": "fr"}},
        {"provider": "wikidata", "query": "ok query", "extra": 1},
        {"provider": "shodan", "query": "ok query"},
    ],
)
def test_invalid_search_requests(client: TestClient, db_session: Session, payload: dict) -> None:
    case = make_case(db_session)
    response = client.post(f"/api/cases/{case.id}/discovery/searches", json=payload)
    assert response.status_code == 422
    assert db_session.scalar(select(DiscoverySearch.id)) is None


def test_archived_and_unknown_cases(client: TestClient, db_session: Session) -> None:
    archived = make_case(
        db_session, status="archived", archived_at=make_case(db_session).created_at
    )
    response = client.post(
        f"/api/cases/{archived.id}/discovery/searches",
        json={"provider": "wikidata", "query": "Bank Indonesia"},
    )
    assert (response.status_code, response.json()["error"]["code"]) == (409, "case_archived")
    unknown = client.post(
        f"/api/cases/{uuid.uuid4()}/discovery/searches",
        json={"provider": "wikidata", "query": "Bank Indonesia"},
    )
    assert unknown.status_code == 404
    assert client.get(f"/api/discovery/searches/{uuid.uuid4()}").status_code == 404
    missing = client.post(f"/api/discovery/results/{uuid.uuid4()}/add")
    assert missing.json()["error"]["code"] == "discovery_result_not_found"


def test_add_result_collects_renders_and_queues_indexing(
    client: TestClient, db_session: Session, run_jobs: Callable[[], int], blobs: LocalBlobStore
) -> None:
    case = make_case(db_session)
    found = search(client, case.id, "Bank Indonesia", params={"language": "id"})
    api_results = {r["external_id"]: r for r in found["results"]}
    # The mock answers every search with the same hits; add a result for the bank by
    # pointing the first one at it, as a real search for "Bank Indonesia" would return.
    result = db_session.get(DiscoveryResult, uuid.UUID(api_results["Q3318231"]["id"]))
    assert result is not None
    result.external_id, result.url, result.title = "Q1906161", BANK_URL, "Bank Indonesia"
    db_session.commit()

    added = client.post(f"/api/discovery/results/{result.id}/add")
    assert added.status_code == 202, added.text
    source = added.json()["source"]
    assert added.json()["duplicate"] is False
    assert source["source_type"] == "wikidata_entity"
    assert source["retrieval_method"] == "wikidata_api"
    assert source["adapter"] == "wikidata/0.1"
    assert source["canonical_url"] == BANK_URL
    assert source["source_name"] == "Wikidata"
    assert source["status"] == "pending"
    assert source["found_via"] == {
        "search_id": found["id"],
        "provider": "wikidata",
        "adapter": "wikidata/0.1",
        "query": "Bank Indonesia",
        "searched_at": found["created_at"],
        "rank": 1,
        "external_id": "Q1906161",
    }

    run_jobs()  # the fetch; the queued index job has no handler here
    detail = client.get(f"/api/sources/{source['id']}").json()
    assert detail["status"] == "captured"
    assert detail["final_url"] == BANK_URL
    [document] = detail["documents"]
    assert document["content_type"] == "application/json"
    assert document["parser"] == "wikidata/0.1"
    assert document["parse_status"] == "parsed"
    assert document["language"] == "id"

    text = client.get(f"/api/documents/{document['id']}/text").json()["text"]
    assert text.startswith(HEADER)
    assert "Description: bank sentral Indonesia" in text  # the search language
    assert "Country: Indonesia (Q252)" in text

    # The stored capture is the filtered answer: nothing outside the allowlist.
    stored = db_session.get(Document, uuid.UUID(document["id"]))
    assert stored is not None
    with blobs.open(stored.storage_key) as fh:
        capture = json.loads(fh.read())
    assert capture["id"] == "Q1906161"
    assert "P2002" not in json.dumps(capture)  # social media account
    assert "P154" not in json.dumps(capture)  # logo

    jobs = db_session.scalars(
        select(IngestionJob.kind).where(IngestionJob.source_id == uuid.UUID(source["id"]))
    ).all()
    assert sorted(jobs) == ["fetch_source", "index_document"]

    # The search now shows the result as a source of the case.
    again = client.get(f"/api/discovery/searches/{found['id']}").json()
    assert again["results"][0]["source_id"] == source["id"]


def test_adding_twice_returns_the_existing_source(client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    first = search(client, case.id, "Joko Widodo")
    second = search(client, case.id, "Jokowi")
    one = client.post(f"/api/discovery/results/{first['results'][0]['id']}/add")
    assert one.status_code == 202
    # The same item from another search is the same source (same canonical URL).
    two = client.post(f"/api/discovery/results/{second['results'][0]['id']}/add")
    assert two.status_code == 200
    assert two.json()["duplicate"] is True
    assert two.json()["source"]["id"] == one.json()["source"]["id"]
    assert len(db_session.scalars(select(Source)).all()) == 1


def test_person_capture_keeps_public_roles_only(
    client: TestClient, db_session: Session, run_jobs: Callable[[], int], blobs: LocalBlobStore
) -> None:
    case = make_case(db_session)
    found = search(client, case.id, "Joko Widodo", params={"language": "en"})
    source = client.post(f"/api/discovery/results/{found['results'][0]['id']}/add").json()["source"]
    run_jobs()
    detail = client.get(f"/api/sources/{source['id']}").json()
    text = client.get(f"/api/documents/{detail['documents'][0]['id']}/text").json()["text"]
    assert "Position held: President of Indonesia (Q11755916) (from 2014-10-20" in text
    assert "1961" not in text
    stored = db_session.get(Document, uuid.UUID(detail["documents"][0]["id"]))
    assert stored is not None
    with blobs.open(stored.storage_key) as fh:
        capture = fh.read().decode()
    for pid in ("P569", "P19", "P26", "P40", "P140", "P2002"):
        assert f'"{pid}"' not in capture


def test_collection_failure_is_shown_and_can_be_retried(
    client: TestClient, db_session: Session, run_jobs: Callable[[], int], api: WikidataApi
) -> None:
    case = make_case(db_session)
    found = search(client, case.id, "Joko Widodo")
    source = client.post(f"/api/discovery/results/{found['results'][1]['id']}/add").json()["source"]
    run_jobs()  # Q108892779 is not in the mock: Wikidata answers no-such-entity
    failed = client.get(f"/api/sources/{source['id']}").json()
    assert (failed["status"], failed["error_code"]) == ("failed", "entity_not_found")

    api.entities["Q108892779"] = dict(api.entities["Q3318231"], id="Q108892779")
    retried = client.post(f"/api/sources/{source['id']}/retry")
    assert retried.status_code == 202, retried.text
    run_jobs()
    assert client.get(f"/api/sources/{source['id']}").json()["status"] == "captured"


def test_add_to_archived_case_is_refused(client: TestClient, db_session: Session) -> None:
    case = make_case(db_session)
    found = search(client, case.id)
    assert client.post(f"/api/cases/{case.id}/archive").status_code == 200
    response = client.post(f"/api/discovery/results/{found['results'][0]['id']}/add")
    assert (response.status_code, response.json()["error"]["code"]) == (409, "case_archived")
