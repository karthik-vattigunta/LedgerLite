"""Domain errors: each class names the bussiness rule that was broken."""

from decimal import Decimal

from .enums import Currency


class LedgerError(Exception):
    """Base class for every rule the ledger refuses to break."""


class InvalidAmountError(LedgerError):
    """An amount was zero or negative."""

    def __init__(self, amount: Decimal):
        self.amount = amount
        super().__init__(f"Amount must be greater than zero, got {amount}")


class CurrencyMissmatchError(LedgerError):
    """Money was in one currency was used where need to use other currency was required.."""

    def __init__(self, expected: Currency, got: Currency):
        self.expected = expected
        self.got = got
        super().__init__(
            f"Currency mismatch: expected {expected.value}, got {got.value}"
        )


class SameAccountTransferError(LedgerError):
    """A transfer was being happening in the same account."""

    def __init__(self, account_id: str):
        self.account_id = account_id
        super().__init__(f"Cannot transfer from account {account_id} to itself.")


class InvalidMoneyError(LedgerError):
    """money was build from the wrong kind of value (float, str, NaN, string currency)"""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(f"Invalid money: {reason}")


class UnverifiedCustomerError(LedgerError):
    """A customer who is not KYC-verified tried to move money."""

    def __init__(self, customer_id: str):
        self.customer_id = customer_id
        super().__init__(f"Customer {customer_id} is not KYC-verified")


class CustomerNotFoundError(LedgerError):
    """No customer with this id exists."""

    def __init__(self, customer_id: str):
        self.customer_id = customer_id
        super().__init__(f"Customer {customer_id} not found")


class AccountNotFoundError(LedgerError):
    """No account with this id exists."""

    def __init__(self, account_id: str):
        self.account_id = account_id
        super().__init__(f"Account {account_id} not found")


class InsufficientFundsError(LedgerError):
    """The source account doesn't have enough money for the transfer."""

    def __init__(self, account_id: str, balance: Decimal, requested: Decimal):
        self.account_id = account_id
        self.balance = balance
        self.requested = requested
        super().__init__(f"Account {account_id} has {balance}, cannot send {requested}")


class DuplicateTransferError(LedgerError):
    """A transfer with this reference was already made."""

    def __init__(self, reference: str):
        self.reference = reference
        super().__init__(f"Transfer reference {reference} was already used")


class IdempotencyKeyMissingError(LedgerError):
    """Post /transfers was called without a usable Idempotency-key header."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


class IdempotencyKeyReusedError(LedgerError):
    """The same Idempotency-Key was sent again, but with a DIFFERENT request body."""

    def __init__(self, key: str):
        self.key = key
        super().__init__(
            f"Idempotency-Key {key} was already used for a different request"
        )


class IdempotencyKeyInUseError(LedgerError):
    """Two requests with the same Idempotency-Key tried to save at the same time."""

    def __init__(self, key: str):
        self.key = key
        super().__init__(f"Idempotency-Key {key} is already being used")
