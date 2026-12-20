"""Balance cache in Redis (the cache-aside pattern).

The LEDGER in Postgres is the source of truth. Redis only keeps a copy of
recent answers so GET /balance can skip the SUM. Rules:

1. Read:  try Redis -> on a miss, ask the ledger -> save the answer with a TTL.
2. Write: every time ledger entries are COMMITTED, delete the cached balance
          of each account that got an entry (delete, never "update").
3. Money decisions (like "is there enough money?") NEVER read the cache.
4. If Redis is down, everything still works, just slower.
"""

import logging
from decimal import Decimal

import redis
from sqlalchemy import event
from sqlalchemy.orm import Session

from .config import redis_url
from .tables import LedgerEntryRow

log = logging.getLogger("ledgerlite.cache")

TTL_SECONDS = 60  # safety net: even if an invalidation is missed, it dies in 60 s


class BalanceCache:
    """A small wrapper around a Redis client. client=None means "no cache"."""

    def __init__(self, client: redis.Redis | None, ttl_seconds: int = TTL_SECONDS):
        self.client = client
        self.ttl_seconds = ttl_seconds

    @staticmethod
    def key(account_id: int) -> str:
        return f"ledgerlite:balance:{account_id}"

    def get(self, account_id: int) -> Decimal | None:
        """The cached balance, or None on a miss (or if Redis is down)."""
        if self.client is None:
            return None
        try:
            value = self.client.get(self.key(account_id))
        except redis.RedisError as exc:
            log.warning("Redis GET failed, reading the ledger instead: %s", exc)
            return None
        return Decimal(value) if value is not None else None

    def set(self, account_id: int, balance: Decimal) -> None:
        if self.client is None:
            return
        try:
            # Stored as TEXT ("460.00"), never as a float.
            self.client.set(self.key(account_id), str(balance), ex=self.ttl_seconds)
        except redis.RedisError as exc:
            log.warning("Redis SET failed (ignored): %s", exc)

    def invalidate(self, *account_ids: int) -> None:
        if self.client is None or not account_ids:
            return
        try:
            self.client.delete(*(self.key(i) for i in account_ids))
        except redis.RedisError as exc:
            # The TTL will remove the old value within TTL_SECONDS.
            log.warning("Redis DELETE failed, TTL will expire it: %s", exc)


def _build_cache_from_env() -> BalanceCache:
    url = redis_url()
    if url is None:
        return BalanceCache(None)
    client = redis.Redis.from_url(
        url,
        decode_responses=True,  # give us str, not bytes
        socket_timeout=0.5,  # a slow Redis must never make the bank slow
        socket_connect_timeout=0.5,
    )
    return BalanceCache(client)


_cache = _build_cache_from_env()


def get_cache() -> BalanceCache:
    """The app's one cache. Also used as a FastAPI dependency."""
    return _cache


def configure_cache(cache: BalanceCache) -> None:
    """Swap the cache (tests use this to plug in their own Redis)."""
    global _cache
    _cache = cache


# ---------------------------------------------------------------------------
# Invalidate on EVERY posted ledger entry, no matter who posted it.
#
# SQLAlchemy calls these functions for every Session:
#   after_flush   -> remember which accounts got new ledger entries
#   after_commit  -> the entries are now permanent: delete those cache keys
#   after_rollback-> nothing was saved: forget the list
# Deleting AFTER commit matters: deleting before commit lets another request
# read the old balance from Postgres and put it back into the cache.
# ---------------------------------------------------------------------------


@event.listens_for(Session, "after_flush")
def _remember_touched_accounts(session: Session, flush_context) -> None:
    touched = session.info.setdefault("touched_accounts", set())
    for obj in session.new:
        if isinstance(obj, LedgerEntryRow):
            touched.add(obj.account_id)


@event.listens_for(Session, "after_commit")
def _invalidate_after_commit(session: Session) -> None:
    touched = session.info.pop("touched_accounts", None)
    if touched:
        get_cache().invalidate(*touched)


@event.listens_for(Session, "after_rollback")
def _forget_after_rollback(session: Session) -> None:
    session.info.pop("touched_accounts", None)
