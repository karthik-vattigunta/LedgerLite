"""Concurrency tests against real Postgres: race conditions and deadlocks."""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from ledgerlite.errors import InsufficientFundsError
from ledgerlite.repositories import SqlAccountsRepository
from ledgerlite.service import AccountsService

pytestmark = pytest.mark.integration


class SlowBalanceRepository(SqlAccountsRepository):
    """The REAL repository, but it pauses after reading a balance.

    That widens the gap between "check the balance" and "write the debit",
    so if the row lock is missing, the race happens on EVERY run instead of
    only by luck. Used in tests only.
    """

    def balance(self, account_id: int) -> Decimal:
        value = super().balance(account_id)  # the real SQL, unchanged
        time.sleep(0.02)  # 20 ms: plenty of time for other threads to read too
        return value


def run_at_once(session_factory, jobs: list[tuple[int, int, str]]) -> list[str]:
    """Run each (from_id, to_id, amount) job in its own thread, all released together.

    Returns one result per job: "ok", "insufficient", or "error: ...".
    """
    start_line = threading.Barrier(len(jobs))

    def one(job: tuple[int, int, str]) -> str:
        from_id, to_id, amount = job
        start_line.wait()  # every thread waits here, then they ALL go at once
        with session_factory() as session:  # each thread: its OWN session
            service = AccountsService(SlowBalanceRepository(session))
            try:
                service.transfer(from_id, to_id, amount, f"t-{uuid.uuid4().hex}")
                return "ok"
            except InsufficientFundsError:
                return "insufficient"
            except Exception as error:
                return f"error: {type(error).__name__}: {error}"

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(one, jobs))


def test_100_parallel_transfers_never_overdraw(data, session_factory):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"))

    results = run_at_once(session_factory, [(karthik, vattigunta, "10.00")] * 100)

    assert data.balance(karthik) >= Decimal("0.00")  # the main rule
    assert results.count("ok") == 50  # 50 x 10.00 = 500.00
    assert results.count("insufficient") == 50
    assert data.balance(karthik) == Decimal("0.00")
    assert data.balance(vattigunta) == Decimal("500.00")


def test_two_accounts_sending_to_each_other_do_not_deadlock(data, session_factory):
    karthik = data.account(data.customer("Karthik"), balance="500.00")
    vattigunta = data.account(data.customer("Vattigunta"), balance="500.00")

    # 50 transfers each way, all at the same moment
    jobs = [(karthik, vattigunta, "1.00"), (vattigunta, karthik, "1.00")] * 50
    results = run_at_once(session_factory, jobs)

    problems = [r for r in results if r != "ok"]
    assert problems == []  # no "DeadlockDetected", no failures at all
    assert data.balance(karthik) + data.balance(vattigunta) == Decimal("1000.00")
    assert data.balance(karthik) == Decimal("500.00")  # 50 out, 50 in
    assert data.balance(vattigunta) == Decimal("500.00")
