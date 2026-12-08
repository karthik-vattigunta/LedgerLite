"""LedgerLite accounts service: the REST API.

Run it:
    uv run uvicorn ledgerlite.api.main:app --reload
Then open http://127.0.0.1:8000/docs
"""

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from ..errors import (
    AccountNotFoundError,
    CustomerNotFoundError,
    DuplicateTransferError,
    LedgerError,
)
from ..service import AccountsService
from ..store import seeded_store
from .schemas import (
    AccountResponse,
    BalanceResponse,
    OpenAccountRequest,
    TransactionResponse,
    TransferRequest,
    TransferResponse,
)

app = FastAPI(title="LedgerLite Accounts API", version="0.1.0")

_store = seeded_store()


def get_service() -> AccountsService:
    """Dependency: routes ask for a service, they don't build one.

    Tests replace this with app.dependency_overrides to get a fresh store.
    """
    return AccountsService(_store)


# ---------------------------------------------------------------------------
# Domain errors -> HTTP status codes. The ONLY place status codes are decided.
# FastAPI picks the most specific handler: AccountNotFoundError is also a
# LedgerError, but it gets the 404 handler, not the 422 one.
# ---------------------------------------------------------------------------


def problem(status: int, title: str, detail: str) -> JSONResponse:
    """An error body in the Problem Details shape (RFC 9457)."""
    return JSONResponse(
        status_code=status,
        content={"title": title, "status": status, "detail": detail},
    )


@app.exception_handler(CustomerNotFoundError)
@app.exception_handler(AccountNotFoundError)
def not_found(request: Request, exc: Exception) -> JSONResponse:
    return problem(404, "Not found", str(exc))


@app.exception_handler(DuplicateTransferError)
def duplicate(request: Request, exc: Exception) -> JSONResponse:
    return problem(409, "Duplicate request", str(exc))


@app.exception_handler(LedgerError)
def rule_broken(request: Request, exc: Exception) -> JSONResponse:
    # Every other business rule: insufficient funds, unverified customer,
    # same account, currency mismatch, invalid money.
    return problem(422, "Rule broken", str(exc))


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/accounts", status_code=201, response_model=AccountResponse)
def open_account(
    body: OpenAccountRequest,
    service: AccountsService = Depends(get_service),
):
    account = service.open_account(body.customer_id, body.account_type, body.currency)
    return AccountResponse(
        id=account.account_id,
        customer_id=account.owner.customer_id,
        account_type=account.account_type,
        currency=account.currency,
    )


@app.get("/accounts/{account_id}/balance", response_model=BalanceResponse)
def get_balance(account_id: str, service: AccountsService = Depends(get_service)):
    account = service.get_account(account_id)
    return BalanceResponse(
        account_id=account.account_id,
        balance=f"{account.balance():.2f}",
        currency=account.currency,
    )


@app.get(
    "/accounts/{account_id}/transactions",
    response_model=list[TransactionResponse],
)
def list_transactions(account_id: str, service: AccountsService = Depends(get_service)):
    return [
        TransactionResponse(direction=e.direction, amount=f"{e.money.amount:.2f}")
        for e in service.list_transactions(account_id)
    ]


@app.post("/transfers", status_code=201, response_model=TransferResponse)
def create_transfer(
    body: TransferRequest,
    service: AccountsService = Depends(get_service),
):
    record = service.transfer(
        body.from_account_id, body.to_account_id, body.amount, body.reference
    )
    return TransferResponse(**record)
