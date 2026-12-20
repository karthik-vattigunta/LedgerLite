"""Integration test setup: ONE real Postgres container for the whole test run.

Each test starts with EMPTY tables and creates exactly the data it needs.
"""

import os
import uuid
from collections.abc import Iterator
from decimal import Decimal

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from alembic import command
from ledgerlite.api.main import app
from ledgerlite.cache import BalanceCache, configure_cache, get_cache
from ledgerlite.db import get_session
from ledgerlite.enums import AccountType, Currency
from ledgerlite.repositories import SqlAccountsRepository
from ledgerlite.service import AccountsService
from ledgerlite.tables import CustomerRow

IMAGE = "pgvector/pgvector:pg17"
REDIS_IMAGE = "redis:7-alpine"


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    """Start postgress once with the whole run and create the tables with alembic"""
    with PostgresContainer(IMAGE, driver="psycopg") as pg:
        url = pg.get_connection_url()
        os.environ["DATABASE_URL"] = url
        command.upgrade(Config("alembic.ini"), "head")
        yield url


@pytest.fixture(scope="session")
def session_factory(postgres_url):
    """An engine + sessions connected to the container (not your Docker dev DB)."""
    engine = create_engine(postgres_url, pool_size=10, max_overflow=10)
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()


# test data m,anagment every test starts with the empty tables


@pytest.fixture(autouse=True)
def clean_tables(session_factory) -> None:
    """Before EVERY test: empty all tables."""
    with session_factory() as session:
        session.execute(
            text(
                "TRUNCATE idempotency_keys, ledger_entries, transfers, accounts, "
                "customers RESTART IDENTITY CASCADE"
            )
        )
        session.commit()


@pytest.fixture(scope="session")
def redis_client():
    """Start ONE real Redis container for the whole run (only if a test asks)."""
    with RedisContainer(REDIS_IMAGE) as container:
        yield container.get_client(decode_responses=True)


@pytest.fixture
def redis_cache(redis_client) -> Iterator[BalanceCache]:
    """Plug a real Redis cache into the app for one test, then unplug it."""
    redis_client.flushdb()  # every test starts with an empty cache
    previous = get_cache()
    cache = BalanceCache(redis_client)
    configure_cache(cache)
    yield cache
    configure_cache(previous)


class TestData:
    """Creates exactly the rows a test neeeds, with readable nemes"""

    __test__ = False

    def __init__(self, session_factory) -> None:
        self.session_factory = session_factory
        self._bank_account_id: int | None = None

    def customer(self, name: str, kyc_status: str = "VERIFIED") -> int:
        with self.session_factory() as session:
            row = CustomerRow(
                full_name=name,
                email=f"{name.lower()}@example.test",
                kyc_status=kyc_status,
            )
            session.add(row)
            session.commit()
            return row.id

    def account(self, customer_id: int, balance: str = "0.00") -> int:
        with self.session_factory() as session:
            service = AccountsService(SqlAccountsRepository(session))
            account_id = service.open_account(
                customer_id, AccountType.CHECKING, Currency.USD
            ).id
        if Decimal(balance) > 0:
            self.fund(account_id, balance)
        return account_id

    def fund(self, account_id: int, amount: str) -> None:
        """Opening deposit from the bank's own account, so it's double-entry."""
        with self.session_factory() as session:
            repo = SqlAccountsRepository(session)
            repo.add_transfer(
                f"fund-{uuid.uuid4().hex}",
                self._bank_account(session, repo),
                account_id,
                Decimal(amount),
                "USD",
            )
            repo.commit()

    def _bank_account(self, session, repo: SqlAccountsRepository) -> int:
        if self._bank_account_id is None:
            bank = CustomerRow(
                full_name="LedgerLite Bank",
                email="bank@example.test",
                kyc_status="VERIFIED",
            )
            session.add(bank)
            session.flush()
            self._bank_account_id = repo.add_account(
                bank.id, "9000000001", "CHECKING", "USD"
            ).id
        return self._bank_account_id

    def transfer(self, from_id: int, to_id: int, amount: str, reference: str):
        with self.session_factory() as session:
            service = AccountsService(SqlAccountsRepository(session))
            return service.transfer(from_id, to_id, amount, reference)

    def balance(self, account_id: int) -> Decimal:
        with self.session_factory() as session:
            return SqlAccountsRepository(session).balance(account_id)


@pytest.fixture
def data(session_factory) -> TestData:
    return TestData(session_factory)


# API, wired to the containers database


@pytest.fixture
def client(session_factory):
    """The REAL API (real repository, real SQL) talking to the container."""

    def container_session():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = container_session
    yield TestClient(app)
    app.dependency_overrides.clear()
