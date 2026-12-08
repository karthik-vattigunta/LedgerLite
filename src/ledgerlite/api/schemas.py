"""The shape of the JSON that comes in and goes out.

These are separate from the domain models on purpose: the API's JSON and the
bank's internal objects change for different reasons.
"""

from pydantic import BaseModel

from ..enums import AccountType, Currency, Direction


class OpenAccountRequest(BaseModel):
    customer_id: str
    account_type: AccountType  # "GOLD" -> 422 automatically
    currency: Currency  # "XYZ" -> 422 automatically


class AccountResponse(BaseModel):
    id: str
    customer_id: str
    account_type: AccountType
    currency: Currency


class BalanceResponse(BaseModel):
    account_id: str
    balance: str  # money is ALWAYS a string in JSON, e.g. "500.00"
    currency: Currency


class TransactionResponse(BaseModel):
    direction: Direction
    amount: str


class TransferRequest(BaseModel):
    from_account_id: str
    to_account_id: str
    amount: str  # a JSON number like 0.1 is rejected with 422
    reference: str  # client-generated id; the same reference twice -> 409


class TransferResponse(BaseModel):
    reference: str
    from_account_id: str
    to_account_id: str
    amount: str
    currency: Currency
