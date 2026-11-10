import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.usefixtures("db_engine")


def _create(client: TestClient, **fields: object) -> dict:
    response = client.post("/api/cases", json={"title": "Flood relief funds", **fields})
    assert response.status_code == 201, response.text
    return response.json()


# --- create -----------------------------------------------------------------------


def test_create_returns_full_case(db_client: TestClient) -> None:
    case = _create(
        db_client, description="  Track spending  ", objective="Where did it go?", scope="2025"
    )

    assert uuid.UUID(case["id"])
    assert case["title"] == "Flood relief funds"
    assert case["description"] == "Track spending"  # whitespace stripped
    assert case["objective"] == "Where did it go?"
    assert case["scope"] == "2025"
    assert case["status"] == "active"
    assert case["archived_at"] is None
    assert datetime.fromisoformat(case["created_at"]).tzinfo is not None


def test_create_turns_blank_optional_text_into_null(db_client: TestClient) -> None:
    case = _create(db_client, description="   ", objective="")

    assert case["description"] is None
    assert case["objective"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"title": ""},
        {"title": "   "},
        {"title": "x" * 201},
        {"title": "ok", "description": "x" * 10_001},
        {"title": "ok", "status": "archived"},  # status is not client-settable
        {"title": "ok", "unknown": 1},
    ],
)
def test_create_rejects_invalid_payload(db_client: TestClient, payload: dict) -> None:
    response = db_client.post("/api/cases", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_title_at_max_length_is_accepted(db_client: TestClient) -> None:
    assert _create(db_client, title="x" * 200)["title"] == "x" * 200


def test_unicode_text_round_trips(db_client: TestClient) -> None:
    case = _create(db_client, title="Banjir Jakarta — dana 🚨", scope="Kebon Jeruk")

    fetched = db_client.get(f"/api/cases/{case['id']}").json()
    assert fetched["title"] == "Banjir Jakarta — dana 🚨"


# --- read -----------------------------------------------------------------------


def test_get_returns_case_and_404_for_unknown(db_client: TestClient) -> None:
    case = _create(db_client)

    assert db_client.get(f"/api/cases/{case['id']}").json() == case
    missing = db_client.get(f"/api/cases/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "case_not_found"


def test_get_rejects_malformed_id(db_client: TestClient) -> None:
    assert db_client.get("/api/cases/not-a-uuid").status_code == 422


def test_list_filters_by_status_and_orders_newest_first(db_client: TestClient) -> None:
    first = _create(db_client, title="first")
    second = _create(db_client, title="second")
    archived = _create(db_client, title="archived")
    db_client.post(f"/api/cases/{archived['id']}/archive")

    active = db_client.get("/api/cases").json()
    assert [c["id"] for c in active["items"]] == [second["id"], first["id"]]
    assert active["total"] == 2

    only_archived = db_client.get("/api/cases", params={"status": "archived"}).json()
    assert [c["id"] for c in only_archived["items"]] == [archived["id"]]

    assert db_client.get("/api/cases", params={"status": "all"}).json()["total"] == 3


def test_list_paginates(db_client: TestClient) -> None:
    for i in range(3):
        _create(db_client, title=f"case {i}")

    page = db_client.get("/api/cases", params={"limit": 2, "offset": 2}).json()

    assert len(page["items"]) == 1
    assert (page["total"], page["limit"], page["offset"]) == (3, 2, 2)


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 201}, {"offset": -1}, {"status": "deleted"}]
)
def test_list_rejects_invalid_query(db_client: TestClient, params: dict) -> None:
    assert db_client.get("/api/cases", params=params).status_code == 422


# --- update -----------------------------------------------------------------------


def test_patch_changes_only_given_fields(db_client: TestClient) -> None:
    case = _create(db_client, description="old", objective="keep")

    updated = db_client.patch(
        f"/api/cases/{case['id']}", json={"title": "New title", "description": None}
    ).json()

    assert updated["title"] == "New title"
    assert updated["description"] is None
    assert updated["objective"] == "keep"
    assert datetime.fromisoformat(updated["updated_at"]) > datetime.fromisoformat(
        case["updated_at"]
    )
    assert updated["created_at"] == case["created_at"]


def test_empty_patch_changes_nothing(db_client: TestClient) -> None:
    case = _create(db_client)

    assert db_client.patch(f"/api/cases/{case['id']}", json={}).json() == case


@pytest.mark.parametrize("payload", [{"title": None}, {"title": " "}, {"status": "archived"}])
def test_patch_rejects_invalid_payload(db_client: TestClient, payload: dict) -> None:
    case = _create(db_client)

    assert db_client.patch(f"/api/cases/{case['id']}", json=payload).status_code == 422


def test_patch_unknown_case_is_404(db_client: TestClient) -> None:
    response = db_client.patch(f"/api/cases/{uuid.uuid4()}", json={"title": "x"})

    assert response.status_code == 404


# --- archive / reopen -----------------------------------------------------------


def test_archive_and_reopen(db_client: TestClient) -> None:
    case = _create(db_client)

    archived = db_client.post(f"/api/cases/{case['id']}/archive").json()
    assert archived["status"] == "archived"
    assert archived["archived_at"] is not None

    reopened = db_client.post(f"/api/cases/{case['id']}/reopen").json()
    assert reopened["status"] == "active"
    assert reopened["archived_at"] is None


def test_archive_and_reopen_are_idempotent(db_client: TestClient) -> None:
    case = _create(db_client)
    first = db_client.post(f"/api/cases/{case['id']}/archive").json()

    assert db_client.post(f"/api/cases/{case['id']}/archive").json() == first
    db_client.post(f"/api/cases/{case['id']}/reopen")
    again = db_client.post(f"/api/cases/{case['id']}/reopen")
    assert again.status_code == 200
    assert again.json()["status"] == "active"


def test_archived_case_is_read_only(db_client: TestClient) -> None:
    case = _create(db_client)
    db_client.post(f"/api/cases/{case['id']}/archive")

    response = db_client.patch(f"/api/cases/{case['id']}", json={"title": "changed"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "case_archived"
    assert db_client.get(f"/api/cases/{case['id']}").json()["title"] == case["title"]


@pytest.mark.parametrize("action", ["archive", "reopen"])
def test_archive_actions_on_unknown_case_are_404(db_client: TestClient, action: str) -> None:
    assert db_client.post(f"/api/cases/{uuid.uuid4()}/{action}").status_code == 404


def test_cases_cannot_be_deleted(db_client: TestClient) -> None:
    case = _create(db_client)

    assert db_client.delete(f"/api/cases/{case['id']}").status_code == 405
