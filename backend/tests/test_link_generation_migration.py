"""Revision link_generation_20261107_01 starts every account's link generation at 0."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "ingest_status_guard_20261107_01"
REVISION = "link_generation_20261107_01"


def test_existing_and_new_accounts_start_at_generation_zero(guarded_database):
    target = prepared_target(guarded_database, "link_generation", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            existing = connection.execute(
                text(
                    "INSERT INTO users (email, display_name) VALUES ('old@example.com', 'Old') RETURNING id"
                )
            ).scalar_one()

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.begin() as connection:
            created = connection.execute(
                text(
                    "INSERT INTO users (email, display_name) VALUES ('new@example.com', 'New') RETURNING id"
                )
            ).scalar_one()
            generations = dict(
                connection.execute(text("SELECT id, link_generation FROM users")).all()
            )
        assert generations == {existing: 0, created: 0}

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
    finally:
        engine.dispose()
