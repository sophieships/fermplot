"""Tests for read-only database operator commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.db.operator_database import (
    MEASUREMENT_LAYER_TABLES,
    OperatorDatabaseError,
    _backup_command,
    _parse_url,
    backup,
    performance_baseline,
)

DATABASE_URL = (
    "postgresql+psycopg://fermplot:secret@localhost:5532/fermplot"
)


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
    database_url = (
        "postgresql+psycopg://fermplot:p%2525word@localhost:5532/fermplot"
    )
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
    parsed = _parse_url(
        f"postgresql://fermplot@localhost/fermplot?{parameter}=secret"
    )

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


def test_backup_removes_partial_output_when_executable_is_missing(
    monkeypatch, tmp_path
):
    output = tmp_path / "missing-executable.dump"

    def missing_executable(*args, **kwargs):
        raise FileNotFoundError("pg_dump")

    monkeypatch.setattr("subprocess.run", missing_executable)

    with pytest.raises(FileNotFoundError, match="pg_dump"):
        backup(DATABASE_URL, output)

    assert not output.exists()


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
    assert set(report["dataset"]["measurement_layers"]) == set(
        MEASUREMENT_LAYER_TABLES
    )
    for layer in report["dataset"]["measurement_layers"].values():
        assert layer["row_count_kind"] == "exact"
        assert layer["rows"] == 0
        assert layer["total_bytes"] >= 0

    serialized = json.dumps(report)
    assert "secret" not in serialized
    assert "localhost" not in serialized


@pytest.mark.integration
def test_performance_baseline_counts_each_worker_listener_connection(guarded_database):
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
    assert projection["listener_connections_per_worker"] == 1
    assert projection["projected_app_connection_ceiling"] == 2 * 5 + 3 * 6
