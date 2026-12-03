"""Persistent service records, separate from the immutable AI contracts."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
from threading import RLock
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.engine import Connection, Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import TypeDecorator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return str(uuid4())


class UTCDateTime(TypeDecorator[datetime]):
    """Keep API timestamps timezone-aware on SQLite as well as PostgreSQL."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A database timestamp must include a timezone")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("size >= 0", name="ck_documents_size"),
        CheckConstraint("length(sha256) = 64", name="ck_documents_sha256"),
        Index("ix_documents_sha256", "sha256"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    storage_path: Mapped[str] = mapped_column(Text)
    size: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_runs_status"),
        CheckConstraint("stage IN ('intake', 'collection', 'pre_submission')", name="ck_runs_stage"),
        CheckConstraint("mode = 'stub'", name="ck_runs_mode"),
        CheckConstraint("previous_run_id IS NULL OR previous_run_id != id", name="ck_runs_previous"),
        CheckConstraint("length(packet_sha256) = 64", name="ck_runs_packet_sha256"),
        CheckConstraint("length(input_sha256) = 64", name="ck_runs_input_sha256"),
        CheckConstraint("length(config_sha256) = 64", name="ck_runs_config_sha256"),
        Index("ix_runs_status_created_at", "status", "created_at"),
        Index("ix_runs_case_stage", "case_key", "stage"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    case_key: Mapped[str] = mapped_column(String(16))
    stage: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    mode: Mapped[str] = mapped_column(String(16), default="stub")
    dataset_version: Mapped[str] = mapped_column(String(128))
    packet_sha256: Mapped[str] = mapped_column(String(64))
    input_sha256: Mapped[str] = mapped_column(String(64))
    config_sha256: Mapped[str] = mapped_column(String(64))
    input_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    config: Mapped[dict[str, Any]] = mapped_column(JSON)
    previous_run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), nullable=True)
    result_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class RunDocument(Base):
    __tablename__ = "run_documents"
    __table_args__ = (UniqueConstraint("run_id", "source_key", name="uq_run_documents_source"),)

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(512))
    source_path: Mapped[str] = mapped_column(Text)


class StageExecution(Base):
    __tablename__ = "stage_executions"
    __table_args__ = (
        UniqueConstraint("run_id", "ordinal", name="uq_stage_executions_ordinal"),
        CheckConstraint("ordinal >= 1", name="ck_stage_executions_ordinal"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'skipped')", name="ck_stage_executions_status"),
        Index("ix_stage_executions_run_id", "run_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    ordinal: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    input_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    output_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ReviewRevision(Base):
    __tablename__ = "review_revisions"
    __table_args__ = (
        UniqueConstraint("run_id", "revision", name="uq_review_revisions_revision"),
        CheckConstraint("revision >= 1", name="ck_review_revisions_revision"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"))
    revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class RfqIntake(Base):
    """A newly uploaded RFQ kept as received. It is not an analysis case or run input yet."""

    __tablename__ = "rfq_intakes"
    __table_args__ = (
        CheckConstraint("status IN ('received')", name="ck_rfq_intakes_status"),
        Index("ix_rfq_intakes_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    status: Mapped[str] = mapped_column(String(16), default="received")
    company: Mapped[str | None] = mapped_column(Text, nullable=True)
    division: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The customer's own identifiers stay as written; the internal ID is `id` (T3-2).
    customer: Mapped[str | None] = mapped_column(String(128), nullable=True)
    customer_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    customer_request_rev: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    received_at: Mapped[datetime] = mapped_column(UTCDateTime())
    # The customer's reply deadline, entered by the owner (the main page sorts open RFQs by it). Not parsed from files.
    reply_due_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class RfqIntakeDocument(Base):
    __tablename__ = "rfq_intake_documents"
    __table_args__ = (
        UniqueConstraint("intake_id", "ordinal", name="uq_rfq_intake_documents_ordinal"),
        # Ordinal 1 is the RFQ itself; every later file is an attachment.
        CheckConstraint("(role = 'rfq' AND ordinal = 1) OR (role = 'attachment' AND ordinal > 1)",
                        name="ck_rfq_intake_documents_role"),
    )

    intake_id: Mapped[str] = mapped_column(ForeignKey("rfq_intakes.id"), primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    file_format: Mapped[str] = mapped_column(String(16))


def make_engine(url: str) -> Engine:
    """Create an engine without creating or changing application tables."""
    parsed = make_url(url)
    if parsed.drivername == "postgresql":
        parsed = parsed.set(drivername="postgresql+psycopg")
    options: dict[str, Any] = {"pool_pre_ping": True}
    if parsed.get_backend_name() == "sqlite":
        options["connect_args"] = {"check_same_thread": False, "timeout": 5}
        if not parsed.database or parsed.database == ":memory:":
            options["poolclass"] = StaticPool
    engine = create_engine(parsed, **options)
    if parsed.get_backend_name() == "sqlite":
        @event.listens_for(engine, "connect")
        def configure_sqlite(connection: Any, record: Any) -> None:
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            cursor.close()
    return engine


def session_factory(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, expire_on_commit=False)


_SQLITE_MIGRATION_MUTEX = RLock()
_POSTGRES_MIGRATION_LOCK = 0x4F505449444F4355  # "OPTIDOCU", within signed bigint.


@contextmanager
def _migration_lock(url):
    """Serialize SQLite upgrades across API/worker processes and threads.

    The adjacent lock file remains in place: unlinking it after unlocking could
    let a new process lock a different inode while another process is waiting.
    PostgreSQL serialization happens inside the migration transaction instead.
    """
    parsed = make_url(url) if isinstance(url, str) else url
    if parsed.get_backend_name() != "sqlite":
        yield
        return
    with _SQLITE_MIGRATION_MUTEX:
        if not parsed.database or parsed.database == ":memory:":
            yield
            return
        if parsed.query.get("uri", "false").lower() == "true":
            raise ValueError("SQLite URI migration URLs are unsupported; use a file path or :memory:")
        import fcntl

        database = Path(parsed.database).expanduser().resolve()
        lock_path = database.with_name(f".{database.name}.migration.lock")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(lock_path, flags, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


def migrate(url: str, *, connection: Connection | None = None) -> None:
    """Upgrade with checked-in Alembic revisions; safe to call repeatedly.

    Pass an existing connection for an in-memory database. Otherwise this opens
    and closes its own engine. Paths are resolved independently of the cwd.
    """
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))

    def upgrade(opened: Connection) -> None:
        if opened.dialect.name == "postgresql":
            opened.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _POSTGRES_MIGRATION_LOCK})
        config.attributes["connection"] = opened
        command.upgrade(config, "head")

    target_url = connection.engine.url if connection is not None else make_url(url)
    with _migration_lock(target_url):
        if connection is not None:
            if connection.in_transaction():
                upgrade(connection)
            else:
                with connection.begin():
                    upgrade(connection)
            return
        engine = make_engine(url)
        try:
            with engine.begin() as opened:
                upgrade(opened)
        finally:
            engine.dispose()
