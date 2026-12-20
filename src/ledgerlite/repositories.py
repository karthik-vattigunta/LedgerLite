"""Repositories: the only place that talks to the database.

The service asks questions here ("lock these accounts", "what's the balance?")
and never writes SQL itself.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import case, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .errors import DuplicateTransferError, IdempotencyKeyInUseError
from .tables import (
    AccountRow,
    CustomerRow,
    IdempotencyKeyRow,
    LedgerEntryRow,
    TransferRow,
)


class SqlAccountsRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ---- customers and accounts ------------------------------

    def get_customer(self, customer_id: int) -> CustomerRow | None:
        return self.session.get(CustomerRow, customer_id)

    def get_account(self, account_id: int) -> AccountRow | None:
        return self.session.get(AccountRow, account_id)

    def add_account(
        self, customer_id: int, account_number: str, account_type: str, currency: str
    ) -> AccountRow:
        row = AccountRow(
            customer_id=customer_id,
            account_number=account_number,
            account_type=account_type,
            currency=currency,
        )
        self.session.add(row)
        self.session.flush()
        return row

    def lock_accounts(self, account_ids: list[int]) -> dict[int, AccountRow]:
        """Lock these account rows until the transcation end.
        ORDER BY id = every transfer locks acounts in the same order,
        so two transfers can never wait for each other (no deadlock"""

        stmt = (
            select(AccountRow)
            .where(AccountRow.id.in_(account_ids))
            .order_by(AccountRow.id)
            .with_for_update()
        )
        return {row.id: row for row in self.session.scalars(stmt)}

    # ---- balances and transfers --------------------

    def balance(self, account_id: int) -> Decimal:
        """Credits minus debts, calculated from the ledger ( never stored)."""
        signed = case(
            (LedgerEntryRow.direction == "credit", LedgerEntryRow.amount),
            else_=-LedgerEntryRow.amount,
        )
        total = self.session.scalar(
            select(func.coalesce(func.sum(signed), 0)).where(
                LedgerEntryRow.account_id == account_id
            )
        )
        return Decimal(total)

    def transfer_exists(self, reference: str) -> bool:
        found = self.session.scalar(
            select(TransferRow.id).where(TransferRow.reference == reference)
        )
        return found is not None

    def add_transfer(
        self,
        reference: str,
        from_account_id: int,
        to_account_id: int,
        amount: Decimal,
        currency: str,
    ) -> TransferRow:
        """save 1 transfer + its 2 ledger entries (debt and credit"""

        transfer = TransferRow(
            reference=reference,
            from_account_id=from_account_id,
            to_account_id=to_account_id,
            amount=amount,
            currency=currency,
        )
        transfer.entries = [
            LedgerEntryRow(
                account_id=from_account_id,
                direction="debit",
                amount=amount,
                currency=currency,
            ),
            LedgerEntryRow(
                account_id=to_account_id,
                direction="credit",
                amount=amount,
                currency=currency,
            ),
        ]
        self.session.add(transfer)
        try:
            self.session.flush()
        except IntegrityError as exc:
            if "transfers_reference_key" in str(exc.orig):
                raise DuplicateTransferError(reference) from exc
            raise
        return transfer

    # ----- statement (fitlering + keyset pagination) ---------------------

    def statement(
        self,
        account_id: int,
        date_from: datetime,
        date_to: datetime,
        limit: int,
        after: tuple[datetime, int] | None = None,
    ) -> list[LedgerEntryRow]:
        """One page of entries with date_from <= created_at < date_to.

        `after` is the (created_at, id) of the last row on the previous page.
        """
        stmt = select(LedgerEntryRow).where(
            LedgerEntryRow.account_id == account_id,
            LedgerEntryRow.created_at >= date_from,
            LedgerEntryRow.created_at < date_to,
        )
        if after is not None:
            stmt = stmt.where(
                tuple_(LedgerEntryRow.created_at, LedgerEntryRow.id) > tuple_(*after)
            )
        stmt = stmt.order_by(LedgerEntryRow.created_at, LedgerEntryRow.id).limit(limit)
        return list(self.session.scalars(stmt))

    def get_idempotency_record(self, key: str) -> IdempotencyKeyRow | None:
        return self.session.get(IdempotencyKeyRow, key)

    def save_idempotency_record(
        self, key: str, request_hash: str, status_code: int, response_body: dict
    ) -> None:
        """Add the saved response to the CURRENT transaction (commit saves it).

        The key is the PRIMARY KEY, so if another request already saved this key,
        Postgres refuses the INSERT and we raise IdempotencyKeyInUseError.
        """
        self.session.add(
            IdempotencyKeyRow(
                key=key,
                request_hash=request_hash,
                status_code=status_code,
                response_body=response_body,
            )
        )
        try:
            self.session.flush()
        except IntegrityError as exc:
            if "idempotency_keys_pkey" in str(exc.orig):
                raise IdempotencyKeyInUseError(key) from exc
            raise

    # ---- transaction ----------------------------------------------------------

    def commit(self) -> None:
        self.session.commit()

    def rollback(self) -> None:
        self.session.rollback()
