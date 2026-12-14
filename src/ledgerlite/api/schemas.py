"""The shape of the JSON that comes in and goes out."""

from datetime import datetime

from pydantic import BaseModel

from ..enums import AccountType, Currency, Direction


class OpenAccountRequest(BaseModel):
    customer_id: int
    account_type: AccountType
    currency: Currency


class AccountResponse(BaseModel):
    id: int
    customer_id: int
    account_type: AccountType
    currency: Currency


class BalanceResponse(BaseModel):
    account_id: int
    balance: str  # money is ALWAYS a string in JSON, e.g. "500.00"
    currency: Currency


class TransactionResponse(BaseModel):
    id: int
    created_at: datetime
    direction: Direction
    amount: str


class StatementPage(BaseModel):
    entries: list[TransactionResponse]
    next_cursor: str | None  # None = this is the last page


class TransferRequest(BaseModel):
    from_account_id: int
    to_account_id: int
    amount: str  # a JSON number like 0.1 is rejected with 422
    reference: str  # client-generated id; the same reference twice -> 409


class TransferResponse(BaseModel):
    reference: str
    from_account_id: int
    to_account_id: int
    amount: str
    currency: Currency
