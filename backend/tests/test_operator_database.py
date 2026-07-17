"""Tests for read-only database operator commands."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.db.operator_database import (
    OperatorDatabaseError,
    _backup_command,
    _parse_url,
    backup,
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
