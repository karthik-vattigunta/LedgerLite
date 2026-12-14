"""API tests: real HTTP requests through TestClient, data in memory (no Postgres)."""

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


def transfer(client, **overrides):
    body = {
        "from_account_id": 1,
        "to_account_id": 2,
        "amount": "40.00",
        "reference": "r1",
    }
    body.update(overrides)
    return client.post("/transfers", json=body)


def balance(client, account_id: int) -> str:
    return client.get(f"/accounts/{account_id}/balance").json()["balance"]


# ---- health and accounts -----------------------------------------------------


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_open_account_returns_201(client):
    r = client.post(
        "/accounts",
        json={"customer_id": 1, "account_type": "CHECKING", "currency": "USD"},
    )
    assert r.status_code == 201
    assert balance(client, r.json()["id"]) == "0.00"


def test_balance(client):
    assert client.get("/accounts/1/balance").json() == {
        "account_id": 1,
        "balance": "500.00",
        "currency": "USD",
    }


# ---- Problem Details (RFC 9457) ----------------------------------------------


def test_errors_are_problem_details(client):
    r = client.get("/accounts/99/balance")
    assert r.status_code == 404
    assert r.headers["content-type"] == "application/problem+json"
    body = r.json()
    assert body["type"].endswith("/account-not-found")
    assert body["title"] == "Account not found"
    assert body["status"] == 404
    assert body["instance"] == "/accounts/99/balance"


def test_invalid_body_is_problem_details(client):
    r = client.post("/accounts", json={"customer_id": 1})
    assert r.status_code == 422
    assert r.headers["content-type"] == "application/problem+json"
    assert r.json()["errors"]


def test_unknown_customer_is_404(client):
    r = client.post(
        "/accounts",
        json={"customer_id": 99, "account_type": "CHECKING", "currency": "USD"},
    )
    assert r.status_code == 404


# ---- transfers -----------------------------------------------------------------


def test_transfer_moves_money(client):
    assert transfer(client).status_code == 201
    assert balance(client, 1) == "460.00"
    assert balance(client, 2) == "40.00"


def test_duplicate_reference_is_409_and_money_moves_once(client):
    assert transfer(client).status_code == 201
    assert transfer(client).status_code == 409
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


# ---- statement: filtering + keyset pagination --------------------------------


def test_statement_pages(client):
    transfer(client, reference="r1")
    transfer(client, reference="r2", amount="10.00")
    # account 1 now has 3 entries: deposit 500, debit 40, debit 10

    page1 = client.get("/accounts/1/transactions", params={"limit": 2}).json()
    assert len(page1["entries"]) == 2
    assert page1["next_cursor"]

    page2 = client.get(
        "/accounts/1/transactions",
        params={"limit": 2, "cursor": page1["next_cursor"]},
    ).json()
    assert len(page2["entries"]) == 1
    assert page2["next_cursor"] is None

    ids = [e["id"] for e in page1["entries"] + page2["entries"]]
    assert len(set(ids)) == 3  # no duplicates, no gaps


def test_statement_date_range(client):
    r = client.get(
        "/accounts/1/transactions", params={"from": "2000-01-01", "to": "2000-02-01"}
    )
    assert r.json()["entries"] == []


def test_statement_from_after_to_is_422(client):
    r = client.get(
        "/accounts/1/transactions", params={"from": "2026-02-01", "to": "2026-01-01"}
    )
    assert r.status_code == 422


def test_statement_bad_cursor_is_422(client):
    r = client.get("/accounts/1/transactions", params={"cursor": "not-a-cursor"})
    assert r.status_code == 422
