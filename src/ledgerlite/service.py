"""Use cases: what the bank can do. No FastAPI imports allowed in this file.

The service raises domain errors (AccountNotFoundError, InsufficientFundsError...).
It never decides HTTP status codes. That's the API layer's job.
"""

import uuid
from decimal import Decimal, InvalidOperation

from .enums import AccountType, Currency
from .errors import (
    AccountNotFoundError,
    CustomerNotFoundError,
    DuplicateTransferError,
    InsufficientFundsError,
    InvalidMoneyError,
)
from .models import Account, LedgerEntry, Transfer
from .money import Money
from .store import InMemoryStore


class AccountsService:
    def __init__(self, store: InMemoryStore) -> None:
        self.store = store

    # ---- accounts ---------------------------------------------------------

    def open_account(
        self, customer_id: str, account_type: AccountType, currency: Currency
    ) -> Account:
        customer = self.store.customers.get(customer_id)
        if customer is None:
            raise CustomerNotFoundError(customer_id)
        account_id = f"A-{uuid.uuid4().hex[:8]}"
        account = Account(account_id, customer, account_type, currency)
        self.store.accounts[account_id] = account
        return account

    def get_account(self, account_id: str) -> Account:
        account = self.store.accounts.get(account_id)
        if account is None:
            raise AccountNotFoundError(account_id)
        return account

    def list_transactions(self, account_id: str) -> list[LedgerEntry]:
        return list(self.get_account(account_id).entries)

    # ---- transfers --------------------------------------------------------

    def transfer(
        self, from_account_id: str, to_account_id: str, amount: str, reference: str
    ) -> dict:
        """Move money between two accounts. The ORDER of the checks matters."""
        # 1. Duplicate first: a retry must never move money a second time.
        if reference in self.store.transfers:
            raise DuplicateTransferError(reference)

        # 2. Both accounts must exist.
        source = self.get_account(from_account_id)
        destination = self.get_account(to_account_id)

        # 3. Turn the text into a Decimal. "abc" is not money.
        try:
            value = Decimal(amount)
        except InvalidOperation:
            raise InvalidMoneyError(f"amount is not a number: {amount!r}") from None

        # 4. Money and Transfer enforce: > 0, 2 decimals, same account,
        #    KYC-verified sender, matching currencies.
        money = Money(value, source.currency)
        transfer = Transfer(source, destination, money)

        # 5. Enough money? Checked BEFORE execute(), so a failed transfer
        #    never writes half of its entries.
        balance = source.balance()
        if balance < money.amount:
            raise InsufficientFundsError(source.account_id, balance, money.amount)

        # 6. Move the money and remember the reference.
        transfer.execute()
        record = {
            "reference": reference,
            "from_account_id": source.account_id,
            "to_account_id": destination.account_id,
            "amount": f"{money.amount:.2f}",
            "currency": money.currency.value,
        }
        self.store.transfers[reference] = record
        return record
