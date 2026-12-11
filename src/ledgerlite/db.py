"""Database setup: one engine (with its connection pool) and a session factory."""

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import database_url


class Base(DeclarativeBase):
    """ Every model inherits from this. base.metadata = the list of all tables"""

engine = create_engine(
    database_url(),
    pool_size=5,
    max_overflow=10,
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(engine, expire_on_commit=False)

def get_session() -> Iterator[Session]:
    """ one session per request: open it, hand it out, always close it """
    with SessionLocal() as session:
        yield session