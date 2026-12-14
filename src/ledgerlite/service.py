"""Use cases: what the bank can do. No FastAPI and no SQL in this file.

The service decides WHAT happens (business rules). The repository decides HOW
data is stored. The service raises domain errors and never picks status codes.
"""

import secrets
from datetime import datetime
from decimal import Decimal, InvalidOperation

from .enums import AccountType, Currency, KYCStatus
from .errors import (
    AccountNotFoundError,
    CustomerNotFoundError,
    DuplicateTransferError,
    InsufficientFundsError,
    InvalidMoneyError,
)
from .models import Account, Customer, Transfer
from .money import Money


def to_domain_account(row) -> Account:
    """Turn a database row into a domain Account, so the domain rules can check it."""
    owner = Customer(
        str(row.customer.id),
        row.customer.full_name,
        KYCStatus(row.customer.kyc_status),
    )
    return Account(
        str(row.id), owner, AccountType(row.account_type), Currency(row.currency)
    )


class AccountsService:
    def __init__(self, repo) -> None:
        self.repo = repo

    # ---- accounts -------------------------------------------------------------

    def open_account(
        self, customer_id: int, account_type: AccountType, currency: Currency
    ):
        if self.repo.get_customer(customer_id) is None:
            raise CustomerNotFoundError(str(customer_id))
        account_number = f"{secrets.randbelow(10**10):010d}"  # 10 random digits
        row = self.repo.add_account(
            customer_id, account_number, account_type.value, currency.value
        )
        self.repo.commit()
        return row

    def get_account(self, account_id: int):
        row = self.repo.get_account(account_id)
        if row is None:
            raise AccountNotFoundError(str(account_id))
        return row

    def balance(self, account_id: int) -> Decimal:
        self.get_account(account_id)  # 404 if it doesn't exist
        return self.repo.balance(account_id)

    def statement(
        self,
        account_id: int,
        date_from: datetime,
        date_to: datetime,
        limit: int,
        after: tuple[datetime, int] | None = None,
    ):
        self.get_account(account_id)
        return self.repo.statement(account_id, date_from, date_to, limit, after)

    # ---- transfers --------------------------------------------------------------

    def transfer(
        self, from_account_id: int, to_account_id: int, amount: str, reference: str
    ):
        """One transaction: lock -> check -> write -> commit.

        If anything fails, nothing is committed: the session rolls back and
        the locks are released.
        """
        # 1. The amount arrives as text: "40.00". "abc" is not money.
        try:
            value = Decimal(amount)
        except InvalidOperation:
            raise InvalidMoneyError(f"amount is not a number: {amount!r}") from None

        # 2. Lock both accounts, lowest id first. Another transfer touching
        #    either account WAITS here until we commit or roll back.
        locked = self.repo.lock_accounts([from_account_id, to_account_id])
        source = locked.get(from_account_id)
        destination = locked.get(to_account_id)
        if source is None:
            raise AccountNotFoundError(str(from_account_id))
        if destination is None:
            raise AccountNotFoundError(str(to_account_id))

        # 3. Duplicate? Checked under the lock, so a retry that waited behind
        #    the original sees it and gets 409 instead of moving money twice.
        if self.repo.transfer_exists(reference):
            raise DuplicateTransferError(reference)

        # 4. Domain rules: amount > 0 and 2 decimals, KYC-verified sender,
        #    not the same account, matching currency.
        money = Money(value, Currency(source.currency))
        Transfer(to_domain_account(source), to_domain_account(destination), money)

        # 5. Enough money? Read AFTER taking the lock, so no other transfer
        #    from this account can change the balance before we write.
        balance = self.repo.balance(from_account_id)
        if balance < money.amount:
            raise InsufficientFundsError(str(from_account_id), balance, money.amount)

        # 6. Write 1 transfer + 2 ledger entries, then commit (locks released).
        row = self.repo.add_transfer(
            reference,
            from_account_id,
            to_account_id,
            money.amount,
            money.currency.value,
        )
        self.repo.commit()
        return row
