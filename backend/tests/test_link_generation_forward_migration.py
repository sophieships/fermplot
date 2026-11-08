"""Revision link_forward_20261107_01 keeps live reset links live and refuses a lower generation."""

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "response_failure_20261107_01"
REVISION = "link_forward_20261107_01"


def test_reset_generation_starts_at_the_link_generation_and_neither_moves_back(guarded_database):
    target = prepared_target(guarded_database, "link_forward", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        with engine.begin() as connection:
            user_id = connection.execute(
                text(
                    "INSERT INTO users (email, display_name, link_generation) "
                    "VALUES ('old@example.com', 'Old', 3) RETURNING id"
                )
            ).scalar_one()

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        with engine.begin() as connection:
            generations = connection.execute(
                text("SELECT link_generation, reset_generation FROM users WHERE id = :id"),
                {"id": user_id},
            ).one()
            assert tuple(generations) == (3, 3)
            connection.execute(
                text("UPDATE users SET link_generation = 4, reset_generation = 5 WHERE id = :id"),
                {"id": user_id},
            )
        for column in ("link_generation", "reset_generation"):
            lowered = f"UPDATE users SET {column} = 2 WHERE id = :id"
            assert _refused(engine, lowered, {"id": user_id})[0] == "23514"

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
    finally:
        engine.dispose()
