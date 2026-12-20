"""Settings come from environment variables, never from the code (12-factor)."""

import os


def database_url() -> str:
    """The database address, e.g. postgresql+psycopg://user:pass@host:5432/db"""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError(
            "DATABASE_URL is not set. Example: "
            "export DATABASE_URL=postgresql+psycopg://ledger:ledger@localhost:5432/ledgerlite"
        )
    return url


def redis_url() -> str | None:
    """the redis address, eg redis://localhost:6379/0"""

    return os.environ.get("REDIS_URL") or None
