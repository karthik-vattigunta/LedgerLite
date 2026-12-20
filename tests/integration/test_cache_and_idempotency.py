"""Integration tests for Day 5: a real Redis cache and real idempotency keys."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from ledgerlite.repositories import SqlAccountsRepository
from ledgerlite.service import AccountsService
from ledgerlite.tables import TransferRow

pytestmark = pytest.mark.integration


def body(from_id: int, to_id: int, amount: str = "40.00", reference: str = "api-1"):
    return {
        "from_account_id": from_id,
        "to_account_id": to_id,
        "amount": amount,
        "reference": reference,
    }


def count_transfers(session_factory) -> int:
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(TransferRow))


# ---- Redis cache ----------------------------------------------------------------


def test_balance_is_cached_then_invalidated_by_a_transfer(data, client, redis_cache):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    key = redis_cache.key(karthik)

    # 1. First read: a miss -> SUM in Postgres -> saved in Redis with a TTL.
    r = client.get(f"/v1/accounts/{karthik}/balance")
    assert r.json()["balance"] == "500.00"
    assert redis_cache.client.get(key) == "500.00"
    assert 0 < redis_cache.client.ttl(key) <= 60

    # 2. A transfer COMMITS ledger entries -> both cached balances are deleted.
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    r = client.post("/v1/transfers", json=body(karthik, vattigunta), headers=headers)
    assert r.status_code == 201
    assert redis_cache.client.get(key) is None
    assert redis_cache.client.get(redis_cache.key(vattigunta)) is None

    # 3. The next read is fresh from the ledger (not the old 500.00).
    r = client.get(f"/v1/accounts/{karthik}/balance")
    assert r.json()["balance"] == "460.00"


def test_any_posted_entry_invalidates_even_outside_the_api(data, client, redis_cache):
    """TestData.fund() writes ledger entries straight through the repository,
    without the service or the API. The cache must still be invalidated."""
    karthik = data.account(data.customer("Karthik"), balance="100.00")
    client.get(f"/v1/accounts/{karthik}/balance")  # cache now holds 100.00

    data.fund(karthik, "50.00")

    assert redis_cache.client.get(redis_cache.key(karthik)) is None
    r = client.get(f"/v1/accounts/{karthik}/balance")
    assert r.json()["balance"] == "150.00"


def test_rolled_back_transfer_keeps_the_cache(data, client, redis_cache):
    karthik = data.account(data.customer("Karthik"), balance="30.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    client.get(f"/v1/accounts/{karthik}/balance")

    headers = {"Idempotency-Key": str(uuid.uuid4())}
    r = client.post(
        "/v1/transfers", json=body(karthik, vattigunta, "50.00"), headers=headers
    )
    assert r.status_code == 422  # insufficient funds: nothing committed
    assert redis_cache.client.get(redis_cache.key(karthik)) == "30.00"


# ---- Idempotency ----------------------------------------------------------------


def test_retry_returns_the_saved_response_and_moves_money_once(
    data, client, session_factory
):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    headers = {"Idempotency-Key": "karthik-phone-1"}

    first = client.post(
        "/v1/transfers", json=body(karthik, vattigunta), headers=headers
    )
    retry = client.post(
        "/v1/transfers", json=body(karthik, vattigunta), headers=headers
    )

    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json()
    assert retry.headers["Idempotent-Replayed"] == "true"
    assert data.balance(karthik) == Decimal("460.00")
    assert count_transfers(session_factory) == 2  # 1 funding + 1 transfer


def test_ten_identical_requests_at_the_same_moment_move_money_once(
    data, session_factory
):
    """The phone retried 10 times at once. Exactly ONE transfer may happen,
    and all 10 callers must get the same 201 response."""
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))
    start_line = threading.Barrier(10)

    def one(_):
        start_line.wait()
        with session_factory() as session:
            service = AccountsService(SqlAccountsRepository(session))
            return service.transfer_once(
                "same-key", "same-hash", karthik, vattigunta, "40.00", "ref-1"
            )

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(one, range(10)))

    statuses = {status for status, _, _ in results}
    bodies = [saved_body for _, saved_body, _ in results]
    replayed = [was_replayed for _, _, was_replayed in results]

    assert statuses == {201}
    assert all(b == bodies[0] for b in bodies)  # everyone got the SAME response
    assert replayed.count(False) == 1  # one did the work, 9 were replays
    assert data.balance(karthik) == Decimal("460.00")
    assert count_transfers(session_factory) == 2  # 1 funding + 1 transfer
