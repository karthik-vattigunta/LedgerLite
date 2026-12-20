"""Unit tests for the balance cache (no real Redis: a tiny fake stands in)."""

from decimal import Decimal

import pytest
import redis

from ledgerlite.cache import BalanceCache
from ledgerlite.errors import InsufficientFundsError
from ledgerlite.service import AccountsService


class FakeRedis:
    """Just the 3 Redis commands we use, stored in a dict."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.data[key] = value
        self.ttl[key] = ex

    def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)


class BrokenRedis:
    """A Redis that is down: every command fails."""

    def get(self, *args, **kwargs):
        raise redis.ConnectionError("Redis is down")

    set = delete = get


@pytest.fixture
def fake_redis():
    return FakeRedis()


@pytest.fixture
def service(repo, fake_redis):
    return AccountsService(repo, BalanceCache(fake_redis))


def test_miss_reads_the_ledger_and_fills_the_cache(service, fake_redis):
    assert service.balance(1) == Decimal("500.00")
    assert fake_redis.data["ledgerlite:balance:1"] == "500.00"  # stored as TEXT
    assert fake_redis.ttl["ledgerlite:balance:1"] == 60  # with a TTL


def test_hit_does_not_touch_the_ledger(service, repo, fake_redis):
    fake_redis.data["ledgerlite:balance:1"] = "123.45"
    # Proof it came from Redis: the ledger says 500.00, we got the cached value.
    assert service.balance(1) == Decimal("123.45")


def test_invalidate_deletes_the_key(fake_redis):
    cache = BalanceCache(fake_redis)
    cache.set(1, Decimal("500.00"))
    cache.set(2, Decimal("0.00"))
    cache.invalidate(1, 2)
    assert cache.get(1) is None
    assert cache.get(2) is None


def test_redis_down_still_returns_the_correct_balance(repo):
    service = AccountsService(repo, BalanceCache(BrokenRedis()))
    assert service.balance(1) == Decimal("500.00")  # falls back to the ledger


def test_no_redis_configured_means_no_cache(repo):
    service = AccountsService(repo, BalanceCache(None))
    assert service.balance(1) == Decimal("500.00")


def test_transfer_never_trusts_the_cache(service, fake_redis):
    """The cache says Karthik is rich. The ledger says 500.00. The ledger wins."""
    fake_redis.data["ledgerlite:balance:1"] = "1000000.00"
    with pytest.raises(InsufficientFundsError):
        service.transfer(1, 2, "600.00", "r-big")
