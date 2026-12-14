"""Fire 100 transfers at the SAME moment from one account, then check the result.

Proves: the balance never goes below zero, and every transfer sums to zero.

Run (Docker running, DATABASE_URL set, migrations applied):
    uv run python scripts/parallel_transfers.py
"""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import case, func, select

from ledgerlite.db import SessionLocal
from ledgerlite.enums import AccountType, Currency
from ledgerlite.errors import InsufficientFundsError
from ledgerlite.repositories import SqlAccountsRepository
from ledgerlite.service import AccountsService
from ledgerlite.tables import CustomerRow, LedgerEntryRow

TRANSFERS = 100
AMOUNT = Decimal("10.00")
STARTING_BALANCE = Decimal("500.00")


def setup(run_id: str) -> tuple[int, int]:
    """A verified customer with a source account (500.00) and a target account."""
    with SessionLocal() as session:
        repo = SqlAccountsRepository(session)
        service = AccountsService(repo)

        customer = CustomerRow(
            full_name=f"Race test {run_id}",
            email=f"race-{run_id}@example.test",
            kyc_status="VERIFIED",
        )
        session.add(customer)
        session.flush()

        source = service.open_account(customer.id, AccountType.CHECKING, Currency.USD)
        target = service.open_account(customer.id, AccountType.SAVINGS, Currency.USD)
        funding = service.open_account(customer.id, AccountType.SAVINGS, Currency.USD)

        # Opening deposit, written directly (setup only). It's still double-entry:
        # the funding account plays the bank and goes negative by 500.
        repo.add_transfer(
            f"fund-{run_id}", funding.id, source.id, STARTING_BALANCE, "USD"
        )
        repo.commit()
        return source.id, target.id


def one_transfer(
    i: int, source_id: int, target_id: int, run_id: str, start_line: threading.Barrier
) -> str:
    """One thread = one customer pressing 'send'. Each gets its OWN session."""
    start_line.wait()  # wait until all 100 threads are ready, then GO together
    with SessionLocal() as session:
        service = AccountsService(SqlAccountsRepository(session))
        try:
            service.transfer(source_id, target_id, str(AMOUNT), f"race-{run_id}-{i}")
            return "ok"
        except InsufficientFundsError:
            return "insufficient"
        except Exception as error:
            return f"error: {type(error).__name__}"


def main() -> None:
    run_id = uuid.uuid4().hex[:8]
    source_id, target_id = setup(run_id)
    print(f"Source account {source_id} starts with {STARTING_BALANCE}")
    print(f"Firing {TRANSFERS} transfers of {AMOUNT} at the same moment...\n")

    start_line = threading.Barrier(TRANSFERS)
    with ThreadPoolExecutor(max_workers=TRANSFERS) as pool:
        results = list(
            pool.map(
                lambda i: one_transfer(i, source_id, target_id, run_id, start_line),
                range(TRANSFERS),
            )
        )

    ok = results.count("ok")
    insufficient = results.count("insufficient")
    errors = [r for r in results if r.startswith("error")]

    with SessionLocal() as session:
        final = SqlAccountsRepository(session).balance(source_id)
        signed = case(
            (LedgerEntryRow.direction == "credit", LedgerEntryRow.amount),
            else_=-LedgerEntryRow.amount,
        )
        unbalanced = session.execute(
            select(LedgerEntryRow.transfer_id)
            .group_by(LedgerEntryRow.transfer_id)
            .having(func.sum(signed) != 0)
        ).all()

    print(f"succeeded:          {ok}")
    print(f"insufficient funds: {insufficient}")
    print(f"other errors:       {len(errors)} {errors[:3]}")
    print(f"final balance:      {final}\n")

    expected_ok = int(STARTING_BALANCE / AMOUNT)
    checks = {
        "balance never below zero": final >= 0,
        f"exactly {expected_ok} transfers succeeded": ok == expected_ok,
        "every transfer's entries sum to zero": not unbalanced,
        "no unexpected errors": not errors,
    }
    for name, passed in checks.items():
        print("PASS" if passed else "FAIL", "-", name)
    raise SystemExit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
