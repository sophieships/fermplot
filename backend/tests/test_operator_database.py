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


def test_container_backup_keeps_password_out_of_arguments():
    command = _backup_command(_parse_url(DATABASE_URL), "fermplot-db")

    assert command[:5] == [
        "docker",
        "exec",
        "--env",
        "PGPASSWORD",
        "fermplot-db",
    ]
    assert all("secret" not in argument for argument in command)


def test_host_backup_uses_database_target_without_password():
    command = _backup_command(_parse_url(DATABASE_URL), None)

    assert command[0] == "pg_dump"
    assert command[-4:] == ["--host", "localhost", "--port", "5532"]
    assert all("secret" not in argument for argument in command)


def test_backup_removes_partial_output_when_pg_dump_fails(monkeypatch, tmp_path):
    output = tmp_path / "failed.dump"

    class Result:
        returncode = 1

    monkeypatch.setattr("subprocess.run", lambda *args, **kwargs: Result())

    with pytest.raises(OperatorDatabaseError, match="exit code 1"):
        backup(DATABASE_URL, output, container="fermplot-db")

    assert not output.exists()


def test_backup_removes_partial_output_when_executable_is_missing(
    monkeypatch, tmp_path
):
    output = tmp_path / "missing-executable.dump"

    def missing_executable(*args, **kwargs):
        raise FileNotFoundError("docker")

    monkeypatch.setattr("subprocess.run", missing_executable)

    with pytest.raises(FileNotFoundError, match="docker"):
        backup(DATABASE_URL, output, container="fermplot-db")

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
