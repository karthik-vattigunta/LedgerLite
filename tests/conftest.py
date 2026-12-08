"""Shared fixtures: every test file in tests/ can use these without importing."""

from decimal import Decimal

import pytest

from ledgerlite.enums import AccountType, Currency, Direction, KYCStatus
from ledgerlite.models import Account, Customer, LedgerEntry
from ledgerlite.money import Money


@pytest.fixture
def verified_customer():
    return Customer("C1", "Ramya", KYCStatus.VERIFIED)


@pytest.fixture
def pending_customer():
    return Customer("C2", "Arjun", KYCStatus.PENDING)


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


@pytest.fixture
def store():
    """A fresh in-memory store with seed data: A1 500.00, A2 0.00, A3 100.00."""
    from ledgerlite.store import seeded_store

    return seeded_store()
