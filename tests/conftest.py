"""Shared test fixtures. No database needed: API tests use an in-memory repository."""

import os

# db.py builds the engine when imported, so it needs a DATABASE_URL.
# Tests never connect to it: they use InMemoryAccountsRepository below.
os.environ.setdefault(
    "DATABASE_URL", "postgresql+psycopg://test:test@localhost:5432/test"
)

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from ledgerlite.enums import AccountType, Currency, Direction, KYCStatus
from ledgerlite.errors import IdempotencyKeyInUseError
from ledgerlite.models import Account, Customer, LedgerEntry
from ledgerlite.money import Money
from ledgerlite.tables import (
    AccountRow,
    CustomerRow,
    IdempotencyKeyRow,
    LedgerEntryRow,
    TransferRow,
)

# ---- domain fixtures (used by test_ledger_rules.py) -------------------------


@pytest.fixture
def verified_customer():
    return Customer("C1", "Karthik", KYCStatus.VERIFIED)


@pytest.fixture
def pending_customer():
    return Customer("C2", "Vattigunta", KYCStatus.PENDING)


@pytest.fixture
def funded_account(verified_customer):
    """A1: checking account with 100.00 USD."""
    account = Account("A1", verified_customer, AccountType.CHECKING, Currency.USD)
    account.post(
        LedgerEntry("A1", Money(Decimal("100.00"), Currency.USD), Direction.CREDIT)
    )
    return account


@pytest.fixture
def empty_account(verified_customer):
    """A2: savings account with 0.00 USD."""
    return Account("A2", verified_customer, AccountType.SAVINGS, Currency.USD)


# ---- in-memory repository (used by test_api.py) -----------------------------


class InMemoryAccountsRepository:
    """Same methods as SqlAccountsRepository, but rows live in Python dicts.

    No locks needed: a test runs in a single thread.
    """

    def __init__(self) -> None:
        self.customers: dict[int, CustomerRow] = {}
        self.accounts: dict[int, AccountRow] = {}
        self.transfers: dict[str, TransferRow] = {}
        self.entries: list[LedgerEntryRow] = []
        self.idempotency: dict[str, IdempotencyKeyRow] = {}

    # -- setup helpers (tests only) --

    def add_customer(self, full_name: str, kyc_status: str) -> CustomerRow:
        row = CustomerRow(
            id=len(self.customers) + 1,
            full_name=full_name,
            email=f"{full_name.lower()}@example.test",
            kyc_status=kyc_status,
        )
        self.customers[row.id] = row
        return row

    def deposit(self, account_id: int, amount: str) -> None:
        self._entry(account_id, "credit", Decimal(amount), "USD")

    def _entry(
        self, account_id: int, direction: str, amount: Decimal, currency: str
    ) -> LedgerEntryRow:
        row = LedgerEntryRow(
            id=len(self.entries) + 1,
            account_id=account_id,
            direction=direction,
            amount=amount,
            currency=currency,
            created_at=datetime.now(UTC),
        )
        self.entries.append(row)
        return row

    # -- the same methods as SqlAccountsRepository --

    def get_customer(self, customer_id: int) -> CustomerRow | None:
        return self.customers.get(customer_id)

    def get_account(self, account_id: int) -> AccountRow | None:
        return self.accounts.get(account_id)

    def add_account(
        self, customer_id: int, account_number: str, account_type: str, currency: str
    ) -> AccountRow:
        row = AccountRow(
            id=len(self.accounts) + 1,
            customer_id=customer_id,
            account_number=account_number,
            account_type=account_type,
            currency=currency,
        )
        row.customer = self.customers[customer_id]
        self.accounts[row.id] = row
        return row

    def lock_accounts(self, account_ids: list[int]) -> dict[int, AccountRow]:
        return {
            i: self.accounts[i] for i in sorted(set(account_ids)) if i in self.accounts
        }

    def balance(self, account_id: int) -> Decimal:
        total = Decimal("0")
        for e in self.entries:
            if e.account_id == account_id:
                total += e.amount if e.direction == "credit" else -e.amount
        return total

    def transfer_exists(self, reference: str) -> bool:
        return reference in self.transfers

    def add_transfer(
        self,
        reference: str,
        from_account_id: int,
        to_account_id: int,
        amount: Decimal,
        currency: str,
    ) -> TransferRow:
        transfer = TransferRow(
            id=len(self.transfers) + 1,
            reference=reference,
            from_account_id=from_account_id,
            to_account_id=to_account_id,
            amount=amount,
            currency=currency,
        )
        transfer.entries = [
            self._entry(from_account_id, "debit", amount, currency),
            self._entry(to_account_id, "credit", amount, currency),
        ]
        self.transfers[reference] = transfer
        return transfer

    def statement(
        self,
        account_id: int,
        date_from: datetime,
        date_to: datetime,
        limit: int,
        after: tuple[datetime, int] | None = None,
    ) -> list[LedgerEntryRow]:
        rows = sorted(
            (
                e
                for e in self.entries
                if e.account_id == account_id and date_from <= e.created_at < date_to
            ),
            key=lambda e: (e.created_at, e.id),
        )
        if after is not None:
            rows = [e for e in rows if (e.created_at, e.id) > after]
        return rows[:limit]

    def get_idempotency_record(self, key: str) -> IdempotencyKeyRow | None:
        return self.idempotency.get(key)

    def save_idempotency_record(
        self, key: str, request_hash: str, status_code: int, response_body: dict
    ) -> None:
        if key in self.idempotency:  # like the PRIMARY KEY in Postgres
            raise IdempotencyKeyInUseError(key)
        self.idempotency[key] = IdempotencyKeyRow(
            key=key,
            request_hash=request_hash,
            status_code=status_code,
            response_body=response_body,
        )

    def commit(self) -> None:
        pass  # nothing to commit in memory

    def rollback(self) -> None:
        pass  # nothing to undo in memory


@pytest.fixture
def repo() -> InMemoryAccountsRepository:
    """Fresh data for every test.

    Customer 1 Karthik (VERIFIED), customer 2 Vattigunta (PENDING).
    Account 1: Karthik checking 500.00 / account 2: Karthik savings 0.00 /
    account 3: Vattigunta checking 100.00
    """
    r = InMemoryAccountsRepository()
    r.add_customer("Karthik", "VERIFIED")
    r.add_customer("Vattigunta", "PENDING")
    r.add_account(1, "1000000001", "CHECKING", "USD")
    r.add_account(1, "2000000001", "SAVINGS", "USD")
    r.add_account(2, "1000000002", "CHECKING", "USD")
    r.deposit(1, "500.00")
    r.deposit(3, "100.00")
    return r
