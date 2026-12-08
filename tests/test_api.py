"""API tests: real HTTP requests through FastAPI's TestClient (no server needed)."""

import pytest
from fastapi.testclient import TestClient

from ledgerlite.api.main import app, get_service
from ledgerlite.service import AccountsService


@pytest.fixture
def client(store):
    """Each test gets the API wired to its OWN fresh store."""
    app.dependency_overrides[get_service] = lambda: AccountsService(store)
    yield TestClient(app)
    app.dependency_overrides.clear()


def transfer(client, **overrides):
    body = {
        "from_account_id": "A1",
        "to_account_id": "A2",
        "amount": "40.00",
        "reference": "r1",
    }
    body.update(overrides)
    return client.post("/transfers", json=body)


# ---- health --------------------------------------------------------------------


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


# ---- accounts ------------------------------------------------------------------


def test_open_account_returns_201(client):
    r = client.post(
        "/accounts",
        json={"customer_id": "C1", "account_type": "CHECKING", "currency": "USD"},
    )
    assert r.status_code == 201
    new_id = r.json()["id"]
    assert client.get(f"/accounts/{new_id}/balance").json()["balance"] == "0.00"


def test_open_account_unknown_customer_is_404(client):
    r = client.post(
        "/accounts",
        json={"customer_id": "NOPE", "account_type": "CHECKING", "currency": "USD"},
    )
    assert r.status_code == 404
    assert r.json()["status"] == 404


@pytest.mark.parametrize(
    "body",
    [
        {"customer_id": "C1", "account_type": "GOLD", "currency": "USD"},
        {"customer_id": "C1", "account_type": "CHECKING", "currency": "XYZ"},
        {"customer_id": "C1"},
    ],
    ids=["bad-type", "bad-currency", "missing-fields"],
)
def test_open_account_invalid_body_is_422(client, body):
    assert client.post("/accounts", json=body).status_code == 422


@pytest.mark.parametrize(
    "path",
    ["/accounts/NOPE/balance", "/accounts/NOPE/transactions"],
)
def test_unknown_account_is_404(client, path):
    assert client.get(path).status_code == 404


def test_balance(client):
    r = client.get("/accounts/A1/balance")
    assert r.status_code == 200
    assert r.json() == {"account_id": "A1", "balance": "500.00", "currency": "USD"}


def test_empty_account_balance_has_two_decimals(client):
    assert client.get("/accounts/A2/balance").json()["balance"] == "0.00"


# ---- transfers -----------------------------------------------------------------


def test_transfer_returns_201(client):
    r = transfer(client)
    assert r.status_code == 201
    assert r.json()["amount"] == "40.00"


def test_transfer_moves_money(client):
    transfer(client)
    assert client.get("/accounts/A1/balance").json()["balance"] == "460.00"
    assert client.get("/accounts/A2/balance").json()["balance"] == "40.00"


def test_transactions_show_both_sides(client):
    transfer(client)
    assert client.get("/accounts/A1/transactions").json()[-1] == {
        "direction": "debit",
        "amount": "40.00",
    }
    assert client.get("/accounts/A2/transactions").json() == [
        {"direction": "credit", "amount": "40.00"}
    ]


def test_duplicate_reference_is_409_and_money_moves_once(client):
    assert transfer(client).status_code == 201
    assert transfer(client).status_code == 409
    assert client.get("/accounts/A1/balance").json()["balance"] == "460.00"


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"amount": "9999.00"}, 422),  # insufficient funds
        ({"from_account_id": "A3", "to_account_id": "A1"}, 422),  # PENDING KYC
        ({"to_account_id": "A1"}, 422),  # same account
        ({"amount": "abc"}, 422),  # not a number
        ({"amount": "-5.00"}, 422),  # negative
        ({"amount": 0.1}, 422),  # JSON number, not a string
        ({"to_account_id": "NOPE"}, 404),  # unknown account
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
    # A rejected transfer never moves money.
    assert client.get("/accounts/A1/balance").json()["balance"] == "500.00"
