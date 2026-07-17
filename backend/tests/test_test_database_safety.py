"""Tests for the disposable integration-database guard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app.db.test_database import (
    TestDatabaseSafetyError as DatabaseSafetyError,
    create_test_database,
    validate_test_database_environment,
    validate_test_upload_storage_path,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_URL = "postgresql+psycopg://app:app@localhost:5532/fermplot_test"
OWNER_URL = "postgresql+psycopg://owner:owner@localhost:5532/fermplot_test"


def _environment(**overrides: str) -> dict[str, str]:
    return {
        "TEST_DATABASE_URL": APP_URL,
        "TEST_MIGRATION_DATABASE_URL": OWNER_URL,
        **overrides,
    }


@pytest.mark.parametrize(
    ("variable_name", "value"),
    [
        ("TEST_DATABASE_URL", ""),
        ("TEST_MIGRATION_DATABASE_URL", ""),
        ("TEST_DATABASE_URL", "sqlite:///fermplot_test"),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/fermplot",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/postgres",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/template1",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/%66ermplot",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/fermplot_test?host=prod",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/"
            "fermplot_test?hostaddr=203.0.113.10",
        ),
        (
            "TEST_DATABASE_URL",
            "postgresql+psycopg://app:app@localhost:5532/fermplot_test?dbname=fermplot",
        ),
    ],
)
def test_rejects_missing_aliased_or_protected_urls(variable_name, value):
    with pytest.raises(DatabaseSafetyError):
        validate_test_database_environment(_environment(**{variable_name: value}))


def test_accepts_encoded_test_name_and_non_routing_query_parameters():
    config = validate_test_database_environment(
        _environment(
            TEST_DATABASE_URL=(
                "postgresql+psycopg://app:app@localhost:5532/"
                "fermplot%5Ftest?sslmode=disable"
            ),
            TEST_MIGRATION_DATABASE_URL=(
                "postgresql+psycopg://owner:owner@localhost:5532/"
                "fermplot%5Ftest?sslmode=disable"
            ),
        )
    )

    assert config.target.database == "fermplot_test"


@pytest.mark.parametrize(
    "migration_url",
    [
        "postgresql+psycopg://owner:owner@elsewhere:5532/fermplot_test",
        "postgresql+psycopg://owner:owner@localhost:5544/fermplot_test",
        "postgresql+psycopg://owner:owner@localhost:5532/fermplot_test_other",
    ],
)
def test_rejects_mismatched_app_and_migration_targets(migration_url):
    with pytest.raises(DatabaseSafetyError, match="same host, port, and database"):
        validate_test_database_environment(
            _environment(TEST_MIGRATION_DATABASE_URL=migration_url)
        )


@pytest.mark.parametrize("configured_name", ["DEVELOPMENT_DATABASE_URL", "DEMO_DATABASE_URL"])
def test_rejects_a_configured_non_test_target(configured_name):
    with pytest.raises(DatabaseSafetyError, match=configured_name):
        validate_test_database_environment(
            _environment(**{configured_name: OWNER_URL})
        )


def test_ci_does_not_bypass_validation():
    with pytest.raises(DatabaseSafetyError):
        validate_test_database_environment(
            {
                "CI": "true",
                "DATABASE_URL": OWNER_URL,
                "TEST_DATABASE_URL": "",
                "TEST_MIGRATION_DATABASE_URL": "",
            }
        )


def test_child_environment_replaces_ambient_database_urls():
    config = validate_test_database_environment(_environment())

    child = config.child_environment(
        {
            "DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
            "MIGRATION_DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
        }
    )

    assert child["DATABASE_URL"] == APP_URL
    assert child["MIGRATION_DATABASE_URL"] == OWNER_URL


def test_child_environment_removes_libpq_routing_aliases():
    config = validate_test_database_environment(_environment())
    ambient = {
        "PGDATABASE": "fermplot",
        "PGHOST": "production",
        "PGHOSTADDR": "203.0.113.10",
        "PGPASSFILE": "/tmp/production.pgpass",
        "PGPASSWORD": "production",
        "PGPORT": "6432",
        "PGSERVICE": "production",
        "PGSERVICEFILE": "/tmp/pg_service.conf",
        "PGUSER": "production",
    }

    child = config.child_environment(ambient)

    assert not set(ambient).intersection(child)


def test_direct_lifecycle_scrubs_and_restores_libpq_routing(monkeypatch):
    config = validate_test_database_environment(_environment())
    monkeypatch.setenv("PGHOSTADDR", "203.0.113.10")
    observed_hostaddr = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, *args, **kwargs):
            return None

        def fetchone(self):
            return (1,)

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return Cursor()

    def connect(*args, **kwargs):
        observed_hostaddr.append(os.getenv("PGHOSTADDR"))
        return Connection()

    monkeypatch.setattr("psycopg.connect", connect)

    assert create_test_database(config) is False
    assert observed_hostaddr == [None]
    assert os.environ["PGHOSTADDR"] == "203.0.113.10"


def test_cli_rejects_ambient_database_alias_without_running_child(tmp_path):
    marker = tmp_path / "child-ran"
    child = f"from pathlib import Path; Path({str(marker)!r}).touch()"
    environment = os.environ.copy()
    environment.update(
        {
            "CI": "true",
            "DATABASE_URL": OWNER_URL,
            "MIGRATION_DATABASE_URL": OWNER_URL,
        }
    )
    environment.pop("TEST_DATABASE_URL", None)
    environment.pop("TEST_MIGRATION_DATABASE_URL", None)

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.db.test_database",
            "run",
            "--",
            sys.executable,
            "-c",
            child,
        ],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 2
    assert "ambient DATABASE_URL values are never used" in completed.stderr
    assert not marker.exists()


def test_cli_exports_validated_urls_to_child(tmp_path):
    output = tmp_path / "environment.json"
    child = (
        "import json, os; "
        f"open({str(output)!r}, 'w').write(json.dumps({{"
        "'database': os.environ['DATABASE_URL'], "
        "'migration': os.environ['MIGRATION_DATABASE_URL'], "
        "'hostaddr': os.environ.get('PGHOSTADDR')"
        "}))"
    )
    environment = os.environ.copy()
    environment.update(_environment())
    environment.update(
        {
            "DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
            "MIGRATION_DATABASE_URL": "postgresql://dev:dev@localhost/fermplot",
            "PGHOSTADDR": "203.0.113.10",
        }
    )

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.db.test_database",
            "run",
            "--",
            sys.executable,
            "-c",
            child,
        ],
        cwd=BACKEND_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(output.read_text()) == {
        "database": APP_URL,
        "migration": OWNER_URL,
        "hostaddr": None,
    }


def test_validation_does_not_open_a_socket(monkeypatch):
    def fail_connect(*args, **kwargs):
        raise AssertionError("validation attempted a database connection")

    monkeypatch.setattr("psycopg.connect", fail_connect)

    config = validate_test_database_environment(_environment())

    assert config.target.database == "fermplot_test"


def test_acceptance_upload_storage_is_limited_to_owned_temp_directory(tmp_path):
    accepted = Path(tempfile.gettempdir()) / "fermplot-acceptance-uploads-example"

    assert validate_test_upload_storage_path(str(accepted)) == accepted.resolve()

    with pytest.raises(DatabaseSafetyError, match="absolute path"):
        validate_test_upload_storage_path("fermplot-acceptance-uploads-relative")
    with pytest.raises(DatabaseSafetyError, match="system temp root"):
        validate_test_upload_storage_path(str(tmp_path / "fermplot-acceptance-uploads-nested"))
