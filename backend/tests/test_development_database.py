"""Tests for the guarded local development database rebuild."""

from __future__ import annotations

import os

import pytest

from app.db.development_database import (
    DevelopmentDatabaseSafetyError,
    reset_development_database,
    validate_development_database_environment,
)

APP_URL = "postgresql+psycopg://fermplot_app:app@localhost:5532/fermplot_dev_test"
OWNER_URL = "postgresql+psycopg://fermplot:owner@localhost:5532/fermplot_dev_test"


def _environment(**overrides: str) -> dict[str, str]:
    return {
        "ENV": "development",
        "WORKSPACE_ENFORCEMENT_ENABLED": "true",
        "DATABASE_URL": APP_URL,
        "MIGRATION_DATABASE_URL": OWNER_URL,
        **overrides,
    }


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"ENV": "production"}, "ENV must be exactly"),
        ({"WORKSPACE_ENFORCEMENT_ENABLED": "false"}, "must be true"),
        ({"DATABASE_URL": ""}, "DATABASE_URL is required"),
        ({"MIGRATION_DATABASE_URL": ""}, "MIGRATION_DATABASE_URL is required"),
        ({"DATABASE_URL": "sqlite:///fermplot"}, "PostgreSQL"),
        (
            {"DATABASE_URL": APP_URL.replace("localhost", "database.example")},
            "same host",
        ),
        (
            {
                "DATABASE_URL": APP_URL.replace(
                    "fermplot_dev_test", "fermplot_other"
                ),
                "MIGRATION_DATABASE_URL": OWNER_URL.replace(
                    "fermplot_dev_test", "fermplot_other"
                ),
            },
            "name 'fermplot_other' is not allowed",
        ),
        (
            {"DATABASE_URL": f"{APP_URL}?hostaddr=203.0.113.10"},
            "cannot route",
        ),
        ({"DEV_DATA_PROFILE": "full"}, "must be one of"),
        ({"UPLOAD_STORAGE_DIR": "/tmp/uploads"}, "not a known local"),
    ],
)
def test_refuses_unsafe_configuration_without_connecting(
    monkeypatch,
    overrides,
    message,
):
    monkeypatch.setattr(
        "psycopg.connect",
        lambda *args, **kwargs: pytest.fail("validation opened a socket"),
    )

    with pytest.raises(DevelopmentDatabaseSafetyError, match=message):
        validate_development_database_environment(_environment(**overrides))


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "db"])
def test_accepts_known_local_hosts_and_defaults_to_minimal(host):
    app_url = APP_URL.replace("localhost", f"[{host}]" if ":" in host else host)
    owner_url = OWNER_URL.replace("localhost", f"[{host}]" if ":" in host else host)

    config, profile = validate_development_database_environment(
        _environment(DATABASE_URL=app_url, MIGRATION_DATABASE_URL=owner_url)
    )

    assert config.target.host == host
    assert profile == "minimal"


@pytest.mark.parametrize("profile", ["none", "minimal", "demo", "scale"])
def test_accepts_every_development_data_profile(profile):
    _, actual = validate_development_database_environment(
        _environment(DEV_DATA_PROFILE=profile)
    )

    assert actual == profile


def test_reset_scrubs_routing_and_structurally_quotes_targets(monkeypatch):
    config, _ = validate_development_database_environment(_environment())
    executions = []
    observed_hostaddr = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, statement, parameters=None):
            executions.append((statement, parameters))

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

    monkeypatch.setenv("PGHOSTADDR", "203.0.113.10")
    monkeypatch.setattr("psycopg.connect", connect)

    reset_development_database(config)

    assert observed_hostaddr == [None]
    assert os.environ["PGHOSTADDR"] == "203.0.113.10"
    assert executions[0][1] == ("fermplot_dev_test",)
    assert all(not isinstance(statement, str) for statement, _ in executions[1:])


def test_child_environment_removes_ambient_routing_aliases():
    config, _ = validate_development_database_environment(_environment())

    child = config.child_environment(
        {
            "PGHOSTADDR": "203.0.113.10",
            "DATABASE_URL": "postgresql://prod/prod",
            "MIGRATION_DATABASE_URL": "postgresql://prod/prod",
        }
    )

    assert "PGHOSTADDR" not in child
    assert child["DATABASE_URL"] == APP_URL
    assert child["MIGRATION_DATABASE_URL"] == OWNER_URL
