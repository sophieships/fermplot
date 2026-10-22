"""Regeneration entrypoint of the value-fidelity oracle refuses unsafe databases."""

from __future__ import annotations

import os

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
