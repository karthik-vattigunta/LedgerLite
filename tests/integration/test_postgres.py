"""Integration tests: the real repository, real SQL and real constraints."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import case, func, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from ledgerlite.errors import DuplicateTransferError, InsufficientFundsError
from ledgerlite.tables import LedgerEntryRow

pytestmark = pytest.mark.integration
# every test in the file needs docker


def test_migration_created_all_tables(session_factory):
    with session_factory() as session:
        tables = set(inspect(session.get_bind()).get_table_names())
    assert {
        "customers",
        "accounts",
        "transfers",
        "ledger_entries",
        "idempotency_keys",
    } <= tables


def test_transfer_is_saved_as_double_entry(data, session_factory):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))

    data.transfer(karthik, vattigunta, "40.00", "t-1")

    assert data.balance(karthik) == Decimal("460.00")
    assert data.balance(vattigunta) == Decimal("40.00")
    signed = case(
        (LedgerEntryRow.direction == "credit", LedgerEntryRow.amount),
        else_=-LedgerEntryRow.amount,
    )
    with session_factory() as session:
        unbalanced = session.execute(
            select(LedgerEntryRow.transfer_id)
            .group_by(LedgerEntryRow.transfer_id)
            .having(func.sum(signed) != 0)
        ).all()
    assert unbalanced == []


def test_duplicate_reference_is_rejected(data):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    data.transfer(karthik, vattigunta, "40.00", "t-1")
    with pytest.raises(DuplicateTransferError):
        data.transfer(karthik, vattigunta, "40.00", "t-1")
    assert data.balance(karthik) == Decimal("460.00")


def test_insufficient_funds_writes_nothing(data):
    karthik = data.account(data.customer("Karthik"), balance="30.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    with pytest.raises(InsufficientFundsError):
        data.transfer(karthik, vattigunta, "50.00", "t-1")
    assert data.balance(karthik) == Decimal("30.00")
    assert data.balance(vattigunta) == Decimal("0.00")


def test_database_refuses_zero_amount(data, session_factory):
    data.account(data.customer("Karthik"), balance="100.00")
    with session_factory() as session:
        with pytest.raises(IntegrityError):  # CHECK (amount > 0) from Day 2
            session.execute(
                text(
                    "INSERT INTO ledger_entries "
                    "(account_id, transfer_id, direction, amount, currency) "
                    "VALUES (1, 1, 'debit', 0, 'USD')"
                )
            )


def test_ledger_is_append_only(data, session_factory):
    karthik = data.account(data.customer("Karthik"), balance="100.00")
    with session_factory() as session:
        with pytest.raises(DBAPIError):  # REVOKE UPDATE from Day 2
            session.execute(text("UPDATE ledger_entries SET amount = 1"))
    with session_factory() as session:
        with pytest.raises(DBAPIError):  # REVOKE DELETE from Day 2
            session.execute(text("DELETE FROM ledger_entries"))
    assert data.balance(karthik) == Decimal("100.00")


def test_api_against_postgres(data, client):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    body = {
        "from_account_id": karthik,
        "to_account_id": vattigunta,
        "amount": "40.00",
        "reference": "api-1",
    }
    first = {"Idempotency-Key": str(uuid.uuid4())}
    second = {"Idempotency-Key": str(uuid.uuid4())}
    assert client.post("/v1/transfers", json=body, headers=first).status_code == 201
    assert client.post("/v1/transfers", json=body, headers=second).status_code == 409
    r = client.get(f"/v1/accounts/{karthik}/balance")
    assert r.json()["balance"] == "460.00"


def test_statement_pagination_against_postgres(data, client):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    data.transfer(karthik, vattigunta, "40.00", "t-1")
    data.transfer(karthik, vattigunta, "10.00", "t-2")
    # Karthik's entries: deposit 500, debit 40, debit 10

    url = f"/v1/accounts/{karthik}/transactions"
    page1 = client.get(url, params={"limit": 2}).json()
    page2 = client.get(url, params={"limit": 2, "cursor": page1["next_cursor"]}).json()

    assert len(page1["entries"]) == 2
    assert len(page2["entries"]) == 1
    assert page2["next_cursor"] is None
