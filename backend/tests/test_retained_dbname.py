"""Retained dump and restore argv: no password and no secret DSN query parameter."""

import sys

import pytest
from sqlalchemy.engine import make_url

from app.db import retained_backup, retained_linux, retained_restore
from app.db.client_dsn import OperatorDatabaseError
from app.services.retained_backup import dump_command
from app.services.retained_restore import restore_command

SECRET_URL = (
    "postgresql+psycopg://app:pw@db:5432/fermplot_test_dsn?sslpassword=secret&sslmode=require"
)


def _dump(url):
    return dump_command(url, snapshot="00000003-00000002-1", output="/b/database.dump")


def _restore(url):
    return restore_command(url, dump_path="/b/database.dump", list_path="/l/restore.list")


@pytest.mark.parametrize("build", [_dump, _restore])
def test_retained_client_refuses_a_secret_query_parameter(build):
    with pytest.raises(OperatorDatabaseError, match="sslpassword"):
        build(make_url(SECRET_URL))


@pytest.mark.parametrize("build", [_dump, _restore])
def test_retained_client_keeps_sslmode_and_drops_the_password(build):
    command = build(make_url("postgresql+psycopg://app:pw@db:5432/fp?sslmode=require"))

    dbname = make_url(command[command.index("--dbname") + 1])
    assert dbname.query == {"sslmode": "require"}
    assert dbname.password is None
    assert all("pw" not in argument for argument in command)


def _refused(monkeypatch, capsys, cli, argv):
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 2
    assert "secret parameter(s): sslpassword" in capsys.readouterr().err


def test_backup_cli_refuses_a_secret_query_before_any_work(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("MIGRATION_DATABASE_URL", SECRET_URL)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(retained_backup, "create_utc_engine", lambda *_: pytest.fail("connected"))

    _refused(
        monkeypatch,
        capsys,
        retained_backup,
        ["retained_backup", "--output", str(tmp_path / "bundle"), "--window-seconds", "60"],
    )
    assert list(tmp_path.iterdir()) == []


def test_restore_cli_refuses_a_secret_query_before_any_work(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("TEST_DATABASE_URL", SECRET_URL)
    monkeypatch.setenv("TEST_MIGRATION_DATABASE_URL", SECRET_URL)
    monkeypatch.setattr(retained_restore, "restore_bundle", lambda *_, **__: pytest.fail("ran"))

    _refused(
        monkeypatch,
        capsys,
        retained_restore,
        [
            "retained_restore",
            "--bundle",
            str(tmp_path),
            "--destination-root",
            str(tmp_path / "root"),
            "--actor",
            "operator",
            "--reason",
            "synthetic",
            "--window-seconds",
            "60",
        ],
    )


@pytest.mark.parametrize("operation", ["backup", "restore"])
def test_linux_launcher_refuses_a_secret_query_before_any_work(
    monkeypatch, capsys, tmp_path, operation
):
    for name in ("MIGRATION_DATABASE_URL", "TEST_DATABASE_URL", "TEST_MIGRATION_DATABASE_URL"):
        monkeypatch.setenv(name, SECRET_URL)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://app:pw@db:5432/fermplot")
    monkeypatch.setattr(retained_linux, "run_linux", lambda **_: pytest.fail("launched"))

    _refused(
        monkeypatch,
        capsys,
        retained_linux,
        [
            "retained_linux",
            operation,
            "--app-image",
            "fermplot:test",
            "--storage-volume",
            "retained",
            "--evidence",
            str(tmp_path),
            "--window-seconds",
            "60",
            "--",
            "--output",
            "/evidence/bundle",
        ],
    )
