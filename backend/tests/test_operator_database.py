"""Tests for read-only database operator commands."""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Event
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from app.db.client_dsn import OperatorDatabaseError
from app.db.operator_database import (
    _backup_command,
    _parse_url,
    _psycopg_dsn,
    backup,
    inventory,
    performance_baseline,
    worker_diagnostics,
)
from app.db.operator_read import bounded_read_cursor

DATABASE_URL = "postgresql+psycopg://fermplot:secret@localhost:5532/fermplot"


def test_host_backup_uses_database_target_without_password():
    command = _backup_command(_parse_url(DATABASE_URL))

    assert command == [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        "--dbname",
        "postgresql://fermplot@localhost:5532/fermplot",
    ]
    assert all("secret" not in argument for argument in command)


def test_backup_preserves_socket_and_query_routing_without_password():
    database_url = (
        "postgresql+psycopg://fermplot:secret@/fermplot"
        "?host=%2Fvar%2Frun%2Fpostgresql"
        "&options=-csearch_path%3Ddemo"
        "&target_session_attrs=read-write"
    )

    command = _backup_command(_parse_url(database_url))

    assert command[-1] == (
        "postgresql://fermplot@/fermplot"
        "?host=%2Fvar%2Frun%2Fpostgresql"
        "&options=-csearch_path%3Ddemo"
        "&target_session_attrs=read-write"
    )
    assert "--host" not in command
    assert "--port" not in command
    assert all("secret" not in argument for argument in command)


def test_backup_decodes_authority_password_once(monkeypatch, tmp_path):
    database_url = "postgresql+psycopg://fermplot:p%2525word@localhost:5532/fermplot"
    captured = {}

    class Result:
        returncode = 0

    def capture_run(command, **kwargs):
        captured["command"] = command
        captured["environment"] = kwargs["env"]
        return Result()

    monkeypatch.setattr("subprocess.run", capture_run)

    backup(database_url, tmp_path / "backup.dump")

    assert captured["environment"]["PGPASSWORD"] == "p%25word"
    assert all(
        secret not in argument
        for argument in captured["command"]
        for secret in ("p%2525word", "p%25word")
    )


@pytest.mark.parametrize(
    "parameter",
    ["oauth_client_secret", "password", "sslpassword"],
)
def test_backup_rejects_secret_query_parameters(parameter):
    parsed = _parse_url(f"postgresql://fermplot@localhost/fermplot?{parameter}=secret")

    with pytest.raises(OperatorDatabaseError, match=parameter):
        _backup_command(parsed)


def test_backup_removes_partial_output_when_pg_dump_fails(monkeypatch, tmp_path):
    output = tmp_path / "failed.dump"

    class Result:
        returncode = 1

    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: Result())

    with pytest.raises(OperatorDatabaseError, match="exit code 1"):
        backup(DATABASE_URL, output)

    assert not output.exists()


def test_backup_removes_partial_output_when_executable_is_missing(monkeypatch, tmp_path):
    output = tmp_path / "missing-executable.dump"

    def missing_executable(*args, **kwargs):
        raise FileNotFoundError("pg_dump")

    monkeypatch.setattr("subprocess.run", missing_executable)

    with pytest.raises(FileNotFoundError, match="pg_dump"):
        backup(DATABASE_URL, output)

    assert not output.exists()


def test_a_backup_killed_mid_dump_leaves_nothing_under_the_final_name(monkeypatch, tmp_path):
    output = tmp_path / "killed.dump"

    def killed_mid_dump(*args, stdout, **kwargs):
        stdout.write(b"PGDMP truncated")
        raise KeyboardInterrupt

    monkeypatch.setattr("subprocess.run", killed_mid_dump)

    with pytest.raises(KeyboardInterrupt):
        backup(DATABASE_URL, output)

    assert list(tmp_path.glob("*.dump")) == []


def test_backup_refuses_to_overwrite_existing_file(tmp_path):
    output = tmp_path / "existing.dump"
    output.write_bytes(b"existing")

    with pytest.raises(OperatorDatabaseError, match="already exists"):
        backup(DATABASE_URL, output)

    assert output.read_bytes() == b"existing"


def test_default_backup_directory_is_ignored():
    gitignore = Path(__file__).resolve().parents[2] / ".gitignore"

    assert "backend/backups/" in gitignore.read_text()


@pytest.mark.parametrize(
    ("argument", "value", "expected_error", "message"),
    [
        ("statement_limit", -1, OperatorDatabaseError, "statement_limit"),
        ("statement_limit", 0, RuntimeError, "connection attempted"),
        ("statement_timeout_ms", -1, OperatorDatabaseError, "statement_timeout_ms"),
        ("statement_timeout_ms", 0, OperatorDatabaseError, "statement_timeout_ms"),
        ("statement_timeout_ms", 1, RuntimeError, "connection attempted"),
        ("api_processes", -1, OperatorDatabaseError, "api_processes"),
        ("worker_processes", -1, OperatorDatabaseError, "worker_processes"),
        ("pool_size", -1, OperatorDatabaseError, "pool_size"),
        ("pool_max_overflow", -1, OperatorDatabaseError, "pool_max_overflow"),
    ],
)
def test_performance_baseline_validates_options(
    monkeypatch, argument, value, expected_error, message
):
    def fail_on_connect(*args, **kwargs):
        raise RuntimeError("connection attempted")

    monkeypatch.setattr("app.db.operator_database.psycopg.connect", fail_on_connect)

    with pytest.raises(expected_error, match=message):
        performance_baseline(DATABASE_URL, **{argument: value})


@pytest.mark.integration
def test_performance_baseline_reports_all_measurement_layers(guarded_database):
    with psycopg.connect(_psycopg_dsn(guarded_database.migration_database_url)) as owner:
        owner.execute("ANALYZE runs")
    report = performance_baseline(
        guarded_database.database_url,
        exact_measurement_counts=True,
        statement_limit=5,
    )

    assert report["report_version"] == 1
    assert report["redaction"] == {
        "connection_target_included": False,
        "credentials_included": False,
        "statement_text_included": False,
        "bound_values_included": False,
    }
    assert set(report["dataset"]["measurement_layers"]) == {
        "measurements_raw",
        "measurements_normalized",
        "measurements",
    }
    for layer in report["dataset"]["measurement_layers"].values():
        assert layer["row_count_kind"] == "exact"
        assert layer["rows"] == 0
        assert layer["total_bytes"] >= 0
    runs = next(r for r in report["relations"] if (r["schema"], r["table"]) == ("public", "runs"))
    assert datetime.fromisoformat(runs["last_analyze_at"]).tzinfo is not None
    for relation in report["relations"]:
        for stamp in ("last_vacuum_at", "last_autovacuum_at", "last_autoanalyze_at"):
            assert relation[stamp] is None or datetime.fromisoformat(relation[stamp])
    assert {"runs_pkey"} <= {
        index["index"] for index in report["indexes"] if index["table"] == "runs"
    }
    statements = report["normalized_statements"]
    assert statements["query_text_included"] is False
    assert isinstance(statements["available"], bool)
    assert len(statements["statements"]) <= 5

    serialized = json.dumps(report)
    url = make_url(guarded_database.database_url)
    assert url.password not in serialized
    assert url.render_as_string(hide_password=False) not in serialized
    assert "localhost" not in serialized


@pytest.mark.integration
def test_performance_baseline_counts_each_worker_job_connection(guarded_database):
    report = performance_baseline(
        guarded_database.database_url,
        statement_limit=1,
        api_processes=2,
        worker_processes=3,
        pool_size=4,
        pool_max_overflow=1,
    )

    projection = report["connections"]["projection"]
    assert projection["connection_ceiling_per_process"] == 5
    assert projection["projected_app_connection_ceiling"] == 2 * 5 + 3 * (
        5 + projection["job_connections_per_worker"]
    )


@pytest.mark.parametrize("seconds", [0, -1, float("inf"), float("nan")])
def test_worker_diagnostics_requires_a_finite_positive_warning_age(seconds):
    with pytest.raises(OperatorDatabaseError, match="positive"):
        worker_diagnostics(DATABASE_URL, warning_seconds=seconds)


@pytest.mark.integration
def test_worker_diagnostics_detects_expired_lease_and_live_short_statement_transaction(
    guarded_database,
):
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
    from app.models.domain import AuditLog, DataSource, IngestionJob, Run
    from app.services.initiating_authority import host_operator
    from app.services.jobs import NewJob, enqueue_unreceipted
    from app.workers import job_queue
    from app.workers.engine import create_worker_engine
    from app.workers.ingestion import INGESTION_KIND
    from tests.ingestion_job_fixtures import expire_ingestion_lease

    engine = create_worker_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            run = Run(workspace_id=LEGACY_QUARANTINE_ID, name="Diagnostic run")
            db.add(run)
            db.flush()
            source = DataSource(
                workspace_id=LEGACY_QUARANTINE_ID,
                run_id=run.id,
                source_type="csv_upload",
                source_name="private-source-name",
            )
            db.add(source)
            db.flush()
            job = IngestionJob(
                data_source_id=source.id, status="pending", current_step="queued", step_details={}
            )
            db.add(job)
            db.flush()
            enqueue_unreceipted(
                db,
                host_operator("diagnostic-test", LEGACY_QUARANTINE_ID),
                NewJob(kind="ingestion", max_attempts=5, id=job.id),
            )
            db.commit()
            job_id = job.id
            claim = job_queue.claim(db, INGESTION_KIND, owner="diagnostic-test")
            db.commit()
            assert claim is not None and claim.job_id == job_id
        expire_ingestion_lease(guarded_database, job_id)
        with Session(engine) as db:
            before_audit = db.query(AuditLog).count()
        with engine.connect() as worker_connection:
            pid = worker_connection.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
            worker_connection.execute(
                text("SELECT id FROM jobs WHERE id = :id FOR KEY SHARE"), {"id": job_id}
            )
            first = worker_diagnostics(guarded_database.database_url, warning_seconds=0.000001)
            worker_connection.exec_driver_sql("SELECT 1")
            second = worker_diagnostics(guarded_database.database_url, warning_seconds=0.000001)
            first_tx = next(tx for tx in first["worker_transactions"] if tx["pid"] == pid)
            second_tx = next(tx for tx in second["worker_transactions"] if tx["pid"] == pid)
            assert first_tx["transaction_started_at"] == second_tx["transaction_started_at"]
            assert first_tx["query_started_at"] != second_tx["query_started_at"]
            assert second_tx["over_warning_age"] is True
            assert second["signals"]["expired_running_jobs"] == 1
            assert second["signals"]["long_worker_transactions"] >= 1
            assert second["running_jobs"][0]["job_id"] == str(job_id)
            assert 3600 < second["running_jobs"][0]["attempt_age_seconds"] < 3900
            assert "private-source-name" not in json.dumps(second)
            assert "SELECT" not in json.dumps(second)
            with Session(engine) as reaper:
                assert job_queue.reap(reaper) == 0
                reaper.rollback()
        with Session(engine) as db:
            assert db.get_one(IngestionJob, job_id).live_status == "running"
            assert db.query(AuditLog).count() == before_audit
    finally:
        engine.dispose()


@pytest.mark.integration
def test_worker_diagnostics_names_blocked_audit_append_without_query_payload(guarded_database):
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session

    from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
    from app.models.domain import AuditAction, TargetType
    from app.services.audit import log_event
    from app.services.audit_context import AuditContext
    from app.workers.engine import create_worker_engine

    engine = create_worker_engine(guarded_database.database_url)
    owner = create_engine(guarded_database.migration_database_url)
    started = Event()
    try:
        with owner.connect() as blocker, ThreadPoolExecutor(max_workers=1) as executor:
            blocker_pid = blocker.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
            blocker.execute(text("LOCK TABLE audit_logs IN SHARE MODE"))

            def append():
                with Session(engine) as waiter:
                    started.set()
                    log_event(
                        waiter,
                        ctx=AuditContext.system(),
                        action=AuditAction.UPDATE,
                        target_type=TargetType.RUN,
                        target_id=str(uuid4()),
                        workspace_id=LEGACY_QUARANTINE_ID,
                        after={"private": "bound-private-value"},
                    )
                    waiter.commit()

            future = executor.submit(append)
            try:
                assert started.wait(2)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    report = worker_diagnostics(guarded_database.database_url)
                    if report["audit_insert_waiters"]:
                        break
                    time.sleep(0.01)
                assert report["signals"]["blocked_audit_inserts"] == 1
                assert report["audit_insert_waiters"][0]["blocking_pids"] == [blocker_pid]
                assert "bound-private-value" not in json.dumps(report)
                assert "INSERT" not in json.dumps(report)
            finally:
                blocker.rollback()
                future.result(timeout=5)
    finally:
        owner.dispose()
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("command", "table"),
    [
        (inventory, "alembic_version"),
        (worker_diagnostics, "ingestion_jobs"),
        (performance_baseline, "runs"),
    ],
    ids=["inventory", "worker_diagnostics", "performance_baseline"],
)
def test_operator_read_fails_at_lock_bound_behind_access_exclusive_lock(
    guarded_database, monkeypatch, command, table
):
    monkeypatch.setattr("app.db.operator_read.LOCK_TIMEOUT_MS", 200)
    with psycopg.connect(_psycopg_dsn(guarded_database.database_url)) as holder:
        holder.execute(
            sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(sql.Identifier(table))
        )
        started = time.monotonic()
        with pytest.raises(OperatorDatabaseError, match="lock_timeout 200 ms"):
            command(guarded_database.database_url)
        assert time.monotonic() - started < 2
        holder.rollback()


@pytest.mark.integration
def test_operator_read_fails_at_statement_bound(guarded_database):
    dsn = _psycopg_dsn(guarded_database.database_url)
    started = time.monotonic()
    with pytest.raises(OperatorDatabaseError, match="statement_timeout 100 ms"):
        with bounded_read_cursor(dsn, statement_timeout_ms=100) as cursor:
            cursor.execute("SELECT pg_sleep(5)")
    assert time.monotonic() - started < 2


@pytest.mark.integration
def test_operator_read_refuses_writes(guarded_database):
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        with bounded_read_cursor(_psycopg_dsn(guarded_database.database_url)) as cursor:
            cursor.execute("CREATE TEMP TABLE operator_read_probe (id integer)")
