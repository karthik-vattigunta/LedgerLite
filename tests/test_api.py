"""API tests: real HTTP requests through TestClient, data in memory (no Postgres)."""

import uuid

import pytest
from fastapi.testclient import TestClient

from ledgerlite.api.main import app, get_service
from ledgerlite.service import AccountsService


@pytest.fixture
def client(repo):
    """The API wired to this test's own in-memory repository."""
    app.dependency_overrides[get_service] = lambda: AccountsService(repo)
    yield TestClient(app)
    app.dependency_overrides.clear()


def transfer(client, key: str | None = None, **overrides):
    """POST /v1/transfers. Every call gets a NEW Idempotency-Key unless given."""
    body = {
        "from_account_id": 1,
        "to_account_id": 2,
        "amount": "40.00",
        "reference": "r1",
    }
    body.update(overrides)
    headers = {"Idempotency-Key": key or str(uuid.uuid4())}
    return client.post("/v1/transfers", json=body, headers=headers)


def balance(client, account_id: int) -> str:
    return client.get(f"/v1/accounts/{account_id}/balance").json()["balance"]


# ---- versioning -------------------------------------------------------------------


def test_health(client):
    assert client.get("/v1/health").json() == {"status": "ok"}


def test_routes_without_v1_are_gone(client):
    assert client.get("/health").status_code == 404
    assert client.get("/accounts/1/balance").status_code == 404


# ---- accounts ---------------------------------------------------------------------


def test_open_account_returns_201(client):
    r = client.post(
        "/v1/accounts",
        json={"customer_id": 1, "account_type": "CHECKING", "currency": "USD"},
    )
    assert r.status_code == 201
    assert balance(client, r.json()["id"]) == "0.00"


def test_balance(client):
    assert client.get("/v1/accounts/1/balance").json() == {
        "account_id": 1,
        "balance": "500.00",
        "currency": "USD",
    }


# ---- Problem Details (RFC 9457) ----------------------------------------------


def test_errors_are_problem_details(client):
    r = client.get("/v1/accounts/99/balance")
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["type"].endswith("/account-not-found")
    assert body["title"] == "Account not found"
    assert body["status"] == 404
    assert body["instance"] == "/v1/accounts/99/balance"


def test_invalid_body_is_problem_details(client):
    r = client.post("/v1/accounts", json={"customer_id": 1})
    assert r.status_code == 422
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["errors"]


def test_unknown_customer_is_404(client):
    r = client.post(
        "/v1/accounts",
        json={"customer_id": 99, "account_type": "CHECKING", "currency": "USD"},
    )
    assert r.status_code == 404


# ---- transfers -----------------------------------------------------------------


def test_transfer_moves_money(client):
    r = transfer(client)
    assert r.status_code == 201
    assert r.json() == {
        "reference": "r1",
        "from_account_id": 1,
        "to_account_id": 2,
        "amount": "40.00",
        "currency": "USD",
    }
    assert balance(client, 1) == "460.00"
    assert balance(client, 2) == "40.00"


def test_duplicate_reference_with_new_key_is_409_and_money_moves_once(client):
    assert transfer(client).status_code == 201
    assert transfer(client).status_code == 409  # same reference, different key
    assert balance(client, 1) == "460.00"


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"amount": "9999.00"}, 422),  # insufficient funds
        ({"from_account_id": 3, "to_account_id": 1}, 422),  # PENDING customer
        ({"to_account_id": 1}, 422),  # same account
        ({"amount": "abc"}, 422),  # not a number
        ({"amount": "-5.00"}, 422),  # negative
        ({"amount": 0.1}, 422),  # JSON number, not a string
        ({"to_account_id": 99}, 404),  # unknown account
    ],
    ids=[
        "insufficient-funds",
        "unverified-customer",
        "same-account",
        "not-a-number",
        "negative",
        "json-number",
        "unknown-account",
    ],
)
def test_transfer_errors(client, overrides, status):
    r = transfer(client, **overrides)
    assert r.status_code == status
    assert r.headers["content-type"] == "application/problem+json"
    assert balance(client, 1) == "500.00"  # a rejected transfer moves nothing


# ---- idempotency ---------------------------------------------------------------


def test_missing_idempotency_key_is_400(client):
    body = {
        "from_account_id": 1,
        "to_account_id": 2,
        "amount": "40.00",
        "reference": "r1",
    }
    r = client.post("/v1/transfers", json=body)  # no header
    assert r.status_code == 400
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["type"].endswith("/idempotency-key-missing")
    assert balance(client, 1) == "500.00"


def test_retry_with_same_key_returns_original_response_and_moves_money_once(client):
    first = transfer(client, key="karthik-phone-1")
    retry = transfer(client, key="karthik-phone-1")  # the "lost response" retry

    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json()  # the ORIGINAL response
    assert first.headers["Idempotent-Replayed"] == "false"
    assert retry.headers["Idempotent-Replayed"] == "true"
    assert balance(client, 1) == "460.00"  # money moved ONCE, not twice


def test_same_key_with_different_body_is_422(client):
    assert transfer(client, key="k-1").status_code == 201
    r = transfer(client, key="k-1", amount="99.00")
    assert r.status_code == 422
    assert r.json()["type"].endswith("/idempotency-key-reused")
    assert balance(client, 1) == "460.00"


def test_failed_transfer_is_not_saved_so_the_same_key_can_retry(client):
    assert transfer(client, key="k-2", amount="9999.00").status_code == 422
    assert transfer(client, key="k-2", amount="9999.00").status_code == 422
    assert balance(client, 1) == "500.00"


# ---- statement: filtering + keyset pagination --------------------------------


def test_statement_pages(client):
    transfer(client, reference="r1")
    transfer(client, reference="r2", amount="10.00")
    # account 1 now has 3 entries: deposit 500, debit 40, debit 10

    page1 = client.get("/v1/accounts/1/transactions", params={"limit": 2}).json()
    assert len(page1["entries"]) == 2
    assert page1["next_cursor"]

    page2 = client.get(
        "/v1/accounts/1/transactions",
        params={"limit": 2, "cursor": page1["next_cursor"]},
    ).json()
    assert len(page2["entries"]) == 1
    assert page2["next_cursor"] is None

    ids = [e["id"] for e in page1["entries"] + page2["entries"]]
    assert len(set(ids)) == 3  # no duplicates, no gaps


def test_statement_date_range(client):
    r = client.get(
        "/v1/accounts/1/transactions",
        params={"from": "2000-01-01", "to": "2000-02-01"},
    )
    assert r.json()["entries"] == []


def test_statement_from_after_to_is_422(client):
    r = client.get(
        "/v1/accounts/1/transactions",
        params={"from": "2026-02-01", "to": "2026-01-01"},
    )
    assert r.status_code == 422


def test_statement_bad_cursor_is_422(client):
    r = client.get("/v1/accounts/1/transactions", params={"cursor": "not-a-cursor"})
    assert r.status_code == 422
