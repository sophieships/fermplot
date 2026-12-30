"""Regeneration entrypoint of the value-fidelity oracle refuses unsafe databases."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import psycopg
import pytest

from app.db.test_database import TestDatabaseSafetyError
from tests import value_fidelity_oracle

DEVELOPMENT_URL = "postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot"
DISPOSABLE_URL = "postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test_vf"


@pytest.fixture
def no_connection(monkeypatch):
    """Fail the test if anything opens a PostgreSQL connection."""
    monkeypatch.setattr(
        psycopg, "connect", lambda *args, **kwargs: pytest.fail("opened a connection")
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://ambient@localhost/unchanged")


def test_regeneration_refuses_a_development_database(monkeypatch, no_connection):
    monkeypatch.setenv("TEST_DATABASE_URL", DEVELOPMENT_URL)
    monkeypatch.setenv("TEST_MIGRATION_DATABASE_URL", DEVELOPMENT_URL)

    with pytest.raises(TestDatabaseSafetyError, match="protected database 'fermplot'"):
        value_fidelity_oracle.main()

    assert os.environ["DATABASE_URL"] == "postgresql+psycopg://ambient@localhost/unchanged"


def test_regeneration_refuses_without_a_migration_database_url(monkeypatch, no_connection):
    monkeypatch.setenv("TEST_DATABASE_URL", DISPOSABLE_URL)
    monkeypatch.delenv("TEST_MIGRATION_DATABASE_URL", raising=False)

    with pytest.raises(TestDatabaseSafetyError, match="TEST_MIGRATION_DATABASE_URL is required"):
        value_fidelity_oracle.main()

    assert os.environ["DATABASE_URL"] == "postgresql+psycopg://ambient@localhost/unchanged"


def test_direct_regeneration_binds_no_engine_before_it_owns_the_disposable_database(tmp_path):
    """Nothing listens on port 1, so taking ownership fails before any database is touched."""
    entrypoint = value_fidelity_oracle.FIXTURE_DIR / "generate_expected.py"
    script = f"""
import os, runpy, sys
import psycopg
try:
    runpy.run_path({str(entrypoint)!r}, run_name="__main__")
except psycopg.OperationalError:
    print("app.db.database" in sys.modules, os.environ["DATABASE_URL"])
"""
    disposable = "postgresql+psycopg://fermplot:fermplot@127.0.0.1:1/fermplot_test_vf"
    completed = subprocess.run(
        [sys.executable, "-c", script],
        env={
            **os.environ,
            "DATABASE_URL": "postgresql+psycopg://fermplot:fermplot@127.0.0.1:1/fermplot",
            "TEST_DATABASE_URL": disposable,
            "TEST_MIGRATION_DATABASE_URL": disposable,
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.stdout.split() == ["False", disposable], completed.stderr


def test_regeneration_refuses_a_process_that_already_bound_an_engine(
    production_app, monkeypatch, no_connection
):
    monkeypatch.setenv("TEST_DATABASE_URL", DISPOSABLE_URL)
    monkeypatch.setenv("TEST_MIGRATION_DATABASE_URL", DISPOSABLE_URL)

    with pytest.raises(TestDatabaseSafetyError, match="already bound"):
        value_fidelity_oracle.main()

    assert os.environ["DATABASE_URL"] == "postgresql+psycopg://ambient@localhost/unchanged"


def test_committed_fixture_is_the_generated_text_of_every_configured_file():
    committed = (value_fidelity_oracle.FIXTURE_DIR / "expected.json").read_text(encoding="utf-8")
    files = json.loads(committed)["files"]

    assert files.keys() == value_fidelity_oracle.FILE_SPECS.keys()
    assert value_fidelity_oracle.fixture_text(files) == committed
