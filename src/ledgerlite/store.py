"""In-memory storage: plain dictionaries. Replaced by PostgreSQL in Week 2."""

from decimal import Decimal

from .enums import AccountType, Currency, Direction, KYCStatus
from .models import Account, Customer, LedgerEntry
from .money import Money


class InMemoryStore:
    """Holds all data while the program runs. Lost when it stops."""

    def __init__(self) -> None:
        self.customers: dict[str, Customer] = {}
        self.accounts: dict[str, Account] = {}
        self.transfers: dict[str, dict] = {}  # reference -> transfer record


def seeded_store() -> InMemoryStore:
    """Build a NEW store with test data. Every call gives a separate copy."""
    store = InMemoryStore()

    verified = Customer("C1", "Ramya", KYCStatus.VERIFIED)
    pending = Customer("C2", "Arjun", KYCStatus.PENDING)
    store.customers = {"C1": verified, "C2": pending}

    a1 = Account("A1", verified, AccountType.CHECKING, Currency.USD)
    a2 = Account("A2", verified, AccountType.SAVINGS, Currency.USD)
    a3 = Account("A3", pending, AccountType.CHECKING, Currency.USD)

    # Opening balances so transfers have money to move.
    a1.post(LedgerEntry("A1", Money(Decimal("500.00"), Currency.USD), Direction.CREDIT))
    a3.post(LedgerEntry("A3", Money(Decimal("100.00"), Currency.USD), Direction.CREDIT))

    store.accounts = {"A1": a1, "A2": a2, "A3": a3}
    return store
