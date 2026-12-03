"""Schema reproduction and persistence tests for the service database."""

from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.schema import CreateIndex, CreateTable

from optidocu.backend.db import (
    Base,
    Document,
    ReviewRevision,
    RfqIntake,
    RfqIntakeDocument,
    Run,
    RunDocument,
    StageExecution,
    make_engine,
    migrate,
    session_factory,
)


HEAD_REVISION = "0004_rfq_intake_reply_due"


@pytest.fixture
def database(tmp_path):
    url = f"sqlite:///{tmp_path / 'backend.sqlite3'}"
    migrate(url)
    engine = make_engine(url)
    yield engine
    engine.dispose()


def run_record(**overrides):
    values = {
        "case_key": "D01",
        "stage": "intake",
        "dataset_version": "fixture-v1",
        "packet_sha256": "a" * 64,
        "input_sha256": "b" * 64,
        "config_sha256": "c" * 64,
        "input_snapshot": {"documents": []},
        "config": {"mode": "stub"},
    }
    values.update(overrides)
    return Run(**values)


def test_migration_and_round_trip_in_a_new_session(database):
    sessions = session_factory(database)
    with sessions.begin() as session:
        document = Document(filename="request.md", media_type="text/markdown", sha256="a" * 64,
                            storage_path="blobs/aa/" + "a" * 64, size=10)
        run = run_record()
        session.add_all([document, run])
        session.flush()
        session.add(RunDocument(run_id=run.id, document_id=document.id,
                                source_key="SCN-D01:RFQ:01", source_path="fixture/request.md"))
        session.add(StageExecution(run_id=run.id, ordinal=1, name="extraction", status="succeeded"))
        session.add(ReviewRevision(run_id=run.id, revision=1, content={"note": "검토 필요"}))
        run_id, document_id = run.id, document.id
    with sessions() as session:
        loaded = session.get(Run, run_id)
        assert loaded.status == "queued"
        assert loaded.mode == "stub"
        assert loaded.created_at.utcoffset().total_seconds() == 0
        assert session.get(Document, document_id).size == 10
        assert session.scalar(select(ReviewRevision)).content["note"] == "검토 필요"
        assert session.scalar(select(StageExecution)).ordinal == 1
        assert session.scalar(select(RunDocument)).document_id == document_id


def test_migration_is_repeatable_and_matches_models(database, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    url = database.url.render_as_string(hide_password=False)
    migrate(url)
    migrate(url)
    assert set(inspect(database).get_table_names()) == {
        "alembic_version", "documents", "runs", "run_documents", "stage_executions", "review_revisions",
        "rfq_intakes", "rfq_intake_documents",
    }
    with database.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD_REVISION
        context = MigrationContext.configure(connection)
        assert compare_metadata(context, Base.metadata) == []


def test_intake_scope_upgrade_preserves_legacy_rows_and_downgrade_protects_bindings(database):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "migrations"))
    with database.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0002_rfq_intakes")
        connection.execute(text(
            "INSERT INTO rfq_intakes (id, status, note, received_at, created_at) "
            "VALUES ('legacy', 'received', 'existing RFQ', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ))
        command.upgrade(config, "head")
        assert tuple(connection.execute(text("SELECT note, company, division FROM rfq_intakes")).one()) == (
            "existing RFQ", None, None
        )
        connection.execute(text("UPDATE rfq_intakes SET company='A', division='Parts' WHERE id='legacy'"))
        with pytest.raises(RuntimeError, match="RFQ 소속"):
            command.downgrade(config, "0002_rfq_intakes")
        assert tuple(connection.execute(text("SELECT company, division FROM rfq_intakes")).one()) == ("A", "Parts")
        # The later reply-deadline revision is undone first; the scope revision then refuses and stays.
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0003_rfq_intake_scope"


def test_reply_deadline_upgrade_keeps_existing_intakes_without_a_deadline(database):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "migrations"))
    with database.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0003_rfq_intake_scope")
        connection.execute(text(
            "INSERT INTO rfq_intakes (id, status, note, received_at, created_at) "
            "VALUES ('before', 'received', 'existing RFQ', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ))
        command.upgrade(config, "head")
        assert tuple(connection.execute(text("SELECT note, reply_due_at FROM rfq_intakes")).one()) == ("existing RFQ", None)
        command.downgrade(config, "0003_rfq_intake_scope")
        assert "reply_due_at" not in {column["name"] for column in inspect(connection).get_columns("rfq_intakes")}
        command.upgrade(config, "head")
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD_REVISION


def test_foreign_keys_are_enforced(database):
    with session_factory(database).begin() as session:
        session.add(ReviewRevision(run_id="missing", revision=1, content={}))
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


@pytest.mark.parametrize("values", [{"status": "unknown"}, {"stage": "tomorrow"}, {"mode": "real"}])
def test_invalid_run_states_are_rejected(database, values):
    with session_factory(database).begin() as session:
        session.add(run_record(**values))
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_duplicate_review_revision_is_rejected(database):
    sessions = session_factory(database)
    with sessions.begin() as session:
        run = run_record()
        session.add(run)
        session.flush()
        run_id = run.id
        session.add(ReviewRevision(run_id=run_id, revision=1, content={"note": "first"}))
    with sessions.begin() as session:
        session.add(ReviewRevision(run_id=run_id, revision=1, content={"note": "second"}))
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def intake_document(session, intake_id, ordinal, role):
    document = Document(filename=f"file-{ordinal}.md", media_type="text/markdown", sha256=f"{ordinal}" * 64,
                        storage_path="blobs/aa/" + "a" * 64, size=1)
    session.add(document)
    session.flush()
    return RfqIntakeDocument(intake_id=intake_id, document_id=document.id, ordinal=ordinal,
                             role=role, file_format="markdown")


def test_rfq_intake_round_trip_keeps_file_order(database):
    sessions = session_factory(database)
    received = datetime(2026, 11, 18, 0, 30, tzinfo=timezone.utc)
    with sessions.begin() as session:
        intake = RfqIntake(customer="고객 B", customer_request_id="REQ-B-2026-0001", received_at=received)
        session.add(intake)
        session.flush()
        session.add_all([intake_document(session, intake.id, 1, "rfq"), intake_document(session, intake.id, 2, "attachment")])
        intake_id = intake.id
    with sessions() as session:
        loaded = session.get(RfqIntake, intake_id)
        assert (loaded.status, loaded.note, loaded.received_at) == ("received", "", received)
        links = session.scalars(select(RfqIntakeDocument).order_by(RfqIntakeDocument.ordinal)).all()
        assert [(link.ordinal, link.role) for link in links] == [(1, "rfq"), (2, "attachment")]


@pytest.mark.parametrize("ordinal, role", [(1, "attachment"), (2, "rfq"), (1, "drawing")])
def test_intake_file_role_must_match_its_position(database, ordinal, role):
    with session_factory(database).begin() as session:
        intake = RfqIntake(received_at=datetime(2026, 11, 18, tzinfo=timezone.utc))
        session.add(intake)
        session.flush()
        session.add(intake_document(session, intake.id, ordinal, role))
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_naive_timestamps_are_rejected(database):
    with session_factory(database).begin() as session:
        session.add(run_record(created_at=datetime(2026, 11, 17)))
        with pytest.raises(StatementError, match="timezone"):
            session.flush()
        session.rollback()


def test_in_memory_migration_can_share_existing_connection():
    engine = make_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            migrate("sqlite:///:memory:", connection=connection)
        with session_factory(engine).begin() as session:
            session.add(run_record(created_at=datetime.now(timezone.utc)))
        with session_factory(engine)() as session:
            assert session.scalar(select(Run)) is not None
    finally:
        engine.dispose()


def test_explicit_url_is_not_overridden_by_environment(tmp_path, monkeypatch):
    target = tmp_path / "requested.sqlite3"
    unwanted = tmp_path / "wrong.sqlite3"
    monkeypatch.setenv("OPTIDOCU_DATABASE_URL", f"sqlite:///{unwanted}")
    migrate(f"sqlite:///{target}")
    assert target.exists()
    assert not unwanted.exists()


def test_simultaneous_startups_upgrade_once(tmp_path):
    url = f"sqlite:///{tmp_path / 'shared.sqlite3'}"
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: migrate(url), range(4)))
    engine = make_engine(url)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == HEAD_REVISION
        assert len(inspect(engine).get_table_names()) == 8
    finally:
        engine.dispose()


def test_separate_processes_share_the_migration_lock(tmp_path):
    root = Path(__file__).resolve().parents[2]
    url = f"sqlite:///{tmp_path / 'processes.sqlite3'}"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root / "src")
    command = [sys.executable, "-c", "import sys; from optidocu.backend.db import migrate; migrate(sys.argv[1])", url]
    processes = [subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for _ in range(3)]
    try:
        for process in processes:
            _out, err = process.communicate(timeout=30)
            assert process.returncode == 0, err
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
    engine = make_engine(url)
    try:
        assert len(inspect(engine).get_table_names()) == 8
    finally:
        engine.dispose()


def test_all_tables_compile_for_postgresql():
    dialect = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        assert "CREATE TABLE" in str(CreateTable(table).compile(dialect=dialect))
        for index in table.indexes:
            assert "CREATE INDEX" in str(CreateIndex(index).compile(dialect=dialect))
