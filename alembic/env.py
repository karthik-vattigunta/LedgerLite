"""Alembic environment: which database to change, and which models to compare."""

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from ledgerlite import tables  # noqa: F401  (loads the 4 models into Base)
from ledgerlite.config import database_url
from ledgerlite.db import Base

config = context.config

# 12-factor: the database address comes from DATABASE_URL, not from alembic.ini
config.set_main_option("sqlalchemy.url", database_url())

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# What autogenerate compares the real database against: your models
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
