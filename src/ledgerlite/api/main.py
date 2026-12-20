"""LedgerLite accounts service: the REST API, backed by PostgreSQL.

Run it (DATABASE_URL must be set):
    uv run uvicorn ledgerlite.api.main:app --reload
Then open http://127.0.0.1:8000/docs
"""

import base64
import hashlib
import logging
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..cache import BalanceCache, get_cache
from ..db import get_session
from ..enums import AccountType, Currency, Direction
from ..errors import (
    AccountNotFoundError,
    CustomerNotFoundError,
    DuplicateTransferError,
    IdempotencyKeyInUseError,
    IdempotencyKeyMissingError,
    IdempotencyKeyReusedError,
    InsufficientFundsError,
    LedgerError,
    UnverifiedCustomerError,
)
from ..repositories import SqlAccountsRepository
from ..service import AccountsService
from .schemas import (
    AccountResponse,
    BalanceResponse,
    OpenAccountRequest,
    StatementPage,
    TransactionResponse,
    TransferRequest,
    TransferResponse,
)

log = logging.getLogger("ledgerlite.api")

app = FastAPI(title="LedgerLite Accounts API", version="0.2.0")

v1 = APIRouter(prefix="/v1")  # every route below is registered on this router


def get_service(
    session: Session = Depends(get_session),
    cache: BalanceCache = Depends(get_cache),
) -> AccountsService:
    """Each request gets its own session -> repository -> service (+ the cache)."""
    return AccountsService(SqlAccountsRepository(session), cache)


# ---------------------------------------------------------------------------
# Global error handler: EVERY error becomes Problem Details (RFC 9457)
# ---------------------------------------------------------------------------

PROBLEM_TYPES = "https://ledgerlite.example/problems/"

# domain error -> (status, type slug, title). Any other LedgerError -> 422.
DOMAIN_ERRORS = {
    CustomerNotFoundError: (404, "customer-not-found", "Customer not found"),
    AccountNotFoundError: (404, "account-not-found", "Account not found"),
    DuplicateTransferError: (409, "duplicate-transfer", "Duplicate transfer"),
    InsufficientFundsError: (422, "insufficient-funds", "Insufficient funds"),
    UnverifiedCustomerError: (422, "unverified-customer", "Customer not verified"),
    IdempotencyKeyMissingError: (
        400,
        "idempotency-key-missing",
        "Idempotency-Key header required",
    ),
    IdempotencyKeyReusedError: (
        422,
        "idempotency-key-reused",
        "Idempotency-Key reused with a different request",
    ),
    IdempotencyKeyInUseError: (
        409,
        "idempotency-key-in-use",
        "Idempotency-Key is being used by another request",
    ),
}


def problem(
    request: Request, status: int, slug: str, title: str, detail: str, **extra
) -> JSONResponse:
    body = {
        "type": PROBLEM_TYPES + slug,
        "title": title,
        "status": status,
        "detail": detail,
        "instance": request.url.path,
        **extra,
    }
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


@app.exception_handler(LedgerError)
def domain_error(request: Request, exc: LedgerError) -> JSONResponse:
    for error_class, (status, slug, title) in DOMAIN_ERRORS.items():
        if isinstance(exc, error_class):
            return problem(request, status, slug, title, str(exc))
    return problem(request, 422, "rule-broken", "Business rule broken", str(exc))


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    return problem(
        request,
        422,
        "invalid-request",
        "Invalid request",
        "The request body or parameters are not valid.",
        errors=jsonable_encoder(exc.errors()),
    )


@app.exception_handler(StarletteHTTPException)
def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    return problem(
        request, exc.status_code, "http-error", "Request failed", str(exc.detail)
    )


@app.exception_handler(Exception)
def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    # The real error goes to the LOGS only. The client never sees internals.
    log.error("Unexpected error on %s", request.url.path, exc_info=exc)
    return problem(
        request, 500, "internal-error", "Internal server error", "Something went wrong."
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@v1.get("/health")
def health() -> dict:
    return {"status": "ok"}


@v1.post("/accounts", status_code=201, response_model=AccountResponse)
def open_account(
    body: OpenAccountRequest, service: AccountsService = Depends(get_service)
):
    row = service.open_account(body.customer_id, body.account_type, body.currency)
    return AccountResponse(
        id=row.id,
        customer_id=row.customer_id,
        account_type=AccountType(row.account_type),
        currency=Currency(row.currency),
    )


@v1.get("/accounts/{account_id}/balance", response_model=BalanceResponse)
def get_balance(account_id: int, service: AccountsService = Depends(get_service)):
    balance = service.balance(account_id)
    account = service.get_account(account_id)
    return BalanceResponse(
        account_id=account_id,
        balance=f"{balance:.2f}",
        currency=Currency(account.currency),
    )


def encode_cursor(created_at: datetime, entry_id: int) -> str:
    """Pack (created_at, id) into URL-safe text. Clients treat it as opaque."""
    raw = f"{created_at.isoformat()}|{entry_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created_at, entry_id = raw.split("|")
        return datetime.fromisoformat(created_at), int(entry_id)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=422, detail="cursor is not valid") from None


@v1.get("/accounts/{account_id}/transactions", response_model=StatementPage)
def statement(
    account_id: int,
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = None,
    service: AccountsService = Depends(get_service),
):
    start = datetime.combine(date_from or date(1970, 1, 1), datetime.min.time(), UTC)
    end = datetime.combine(date_to or date(9999, 12, 31), datetime.min.time(), UTC)
    if start >= end:
        raise HTTPException(status_code=422, detail="'from' must be before 'to'")

    after = decode_cursor(cursor) if cursor else None
    rows = service.statement(account_id, start, end, limit, after)

    next_cursor = None
    if len(rows) == limit:  # a full page: there may be more
        last = rows[-1]
        next_cursor = encode_cursor(last.created_at, last.id)

    return StatementPage(
        entries=[
            TransactionResponse(
                id=r.id,
                created_at=r.created_at,
                direction=Direction(r.direction),
                amount=f"{r.amount:.2f}",
            )
            for r in rows
        ],
        next_cursor=next_cursor,
    )


def require_idempotency_key(key: str | None) -> str:
    if key is None or not key.strip():
        raise IdempotencyKeyMissingError(
            "Send an Idempotency-Key header (for example a UUID) with every transfer."
        )
    if len(key) > 255:
        raise IdempotencyKeyMissingError(
            "Idempotency-Key must be 255 characters or less."
        )
    return key


def fingerprint(body: TransferRequest) -> str:
    """SHA-256 of the request body: same body -> same fingerprint."""
    return hashlib.sha256(body.model_dump_json().encode()).hexdigest()


@v1.post("/transfers", status_code=201, response_model=TransferResponse)
def create_transfer(
    body: TransferRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    service: AccountsService = Depends(get_service),
):
    key = require_idempotency_key(idempotency_key)
    status, saved_body, replayed = service.transfer_once(
        key,
        fingerprint(body),
        body.from_account_id,
        body.to_account_id,
        body.amount,
        body.reference,
    )
    return JSONResponse(
        saved_body,
        status_code=status,
        headers={"Idempotent-Replayed": "true" if replayed else "false"},
    )


# Register the /v1 routes on the app. This line must stay BELOW all the routes.
app.include_router(v1)
