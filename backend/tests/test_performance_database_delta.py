"""Tests for the guarded database workload-delta harness."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

from app.db.test_database import validate_test_database_environment
from scripts.performance.database_delta import DatabaseSnapshot, _report, main

APP_URL = (
    "postgresql+psycopg://app:secret@validated.example:5544/fermplot_test"
)
OWNER_URL = (
    "postgresql+psycopg://owner:secret@validated.example:5544/fermplot_test"
)


def _config():
    return validate_test_database_environment(
        {
            "TEST_DATABASE_URL": APP_URL,
            "TEST_MIGRATION_DATABASE_URL": OWNER_URL,
        }
    )


def test_database_delta_report_omits_targets_commands_and_lsn(monkeypatch):
    config = _config()
    before = DatabaseSnapshot(
        wal_lsn="0/PRIVATE1",
        database_bytes=100,
        relations={"public.measurements": 80, "public.runs": 20},
    )
    after = DatabaseSnapshot(
        wal_lsn="0/PRIVATE2",
        database_bytes=175,
        relations={"public.measurements": 140, "public.runs": 20},
    )
    monkeypatch.setattr(
        "scripts.performance.database_delta._wal_delta",
        lambda *_args: 91,
    )

    report = _report(config, before, after, return_code=0)

    assert report["database_target_included"] is False
    assert report["command_included"] is False
    assert report["wal_bytes"] == 91
    assert report["database_growth_bytes"] == 75
    assert report["relation_growth_bytes"] == {"public.measurements": 60}
    assert "PRIVATE" not in str(report)
    assert "secret" not in str(report)


def test_database_delta_pins_parent_and_child_routing(monkeypatch, capsys):
    config = _config()
    ambient_routing = {
        "PGHOSTADDR": "203.0.113.10",
        "PGPORT": "6432",
        "PGSERVICE": "production",
        "PGSERVICEFILE": "/tmp/production.pg_service.conf",
    }
    for name, value in ambient_routing.items():
        monkeypatch.setenv(name, value)

    expected_cleared = {name: None for name in ambient_routing}
    parent_calls = []

    class Cursor:
        def __init__(self, connection_index):
            self.connection_index = connection_index

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *args, **kwargs):
            return None

        def fetchone(self):
            if self.connection_index == 2:
                return (91,)
            return (f"0/{self.connection_index + 1}", 100 + 75 * self.connection_index)

        def fetchall(self):
            return [("public.measurements", 80 + 60 * self.connection_index)]

    class Connection:
        def __init__(self, connection_index):
            self.connection_index = connection_index
            self.read_only = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return Cursor(self.connection_index)

    def connect(dsn):
        connection_index = len(parent_calls)
        parent_calls.append(
            (dsn, {name: os.environ.get(name) for name in ambient_routing})
        )
        return Connection(connection_index)

    child_call = {}

    def run(command, *, env, check):
        child_call.update(command=command, env=env, check=check)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(
        "scripts.performance.database_delta._parse_args",
        lambda: SimpleNamespace(command=["workload"]),
    )
    monkeypatch.setattr(
        "scripts.performance.database_delta.validate_test_database_environment",
        lambda: config,
    )
    monkeypatch.setattr("scripts.performance.database_delta.psycopg.connect", connect)
    monkeypatch.setattr("scripts.performance.database_delta.subprocess.run", run)

    assert main() == 0

    expected_dsn = "postgresql://app:secret@validated.example:5544/fermplot_test"
    assert parent_calls == [(expected_dsn, expected_cleared)] * 3
    assert child_call["command"] == ["workload"]
    assert child_call["check"] is False
    assert {
        name: child_call["env"][name]
        for name in (
            "DATABASE_URL",
            "MIGRATION_DATABASE_URL",
            "TEST_DATABASE_URL",
            "TEST_MIGRATION_DATABASE_URL",
        )
    } == {
        "DATABASE_URL": APP_URL,
        "MIGRATION_DATABASE_URL": OWNER_URL,
        "TEST_DATABASE_URL": APP_URL,
        "TEST_MIGRATION_DATABASE_URL": OWNER_URL,
    }
    assert not set(ambient_routing).intersection(child_call["env"])
    assert {name: os.environ[name] for name in ambient_routing} == ambient_routing
    assert json.loads(capsys.readouterr().out)["wal_bytes"] == 91
