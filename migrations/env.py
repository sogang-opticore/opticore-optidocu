"""Run schema migrations against SQLite or PostgreSQL."""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import text

from optidocu.backend.db import Base, _POSTGRES_MIGRATION_LOCK, _migration_lock, make_engine

config = context.config
target_metadata = Base.metadata


def database_url() -> str:
    return os.environ.get("OPTIDOCU_DATABASE_URL") or config.get_main_option("sqlalchemy.url")


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_with_connection(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        run_with_connection(connection)
        return
    url = database_url()
    with _migration_lock(url):
        engine = make_engine(url)
        try:
            with engine.begin() as connection:
                if connection.dialect.name == "postgresql":
                    connection.execute(text("SELECT pg_advisory_xact_lock(:key)"),
                                       {"key": _POSTGRES_MIGRATION_LOCK})
                run_with_connection(connection)
        finally:
            engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
