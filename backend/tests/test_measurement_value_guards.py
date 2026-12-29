"""Database enforcement of finite measurement channel coordinates and run states."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

INFINITY_CONSTRAINED_TABLES = ("measurement_channels",)


def test_measurement_channels_carry_the_infinity_guards(migrated_engine):
    with migrated_engine.connect() as connection:
        constrained = set(
            connection.execute(
                text(
                    """
                    SELECT conrelid::regclass::text
                    FROM pg_constraint
                    WHERE contype = 'c' AND conname LIKE 'chk\\_%\\_not\\_infinite'
                    """
                )
            ).scalars()
        )
    assert constrained == set(INFINITY_CONSTRAINED_TABLES)


def test_the_database_refuses_unknown_run_lifecycle_states(migrated_engine):
    with pytest.raises(IntegrityError, match="chk_runs_status"):
        with migrated_engine.begin() as connection:
            connection.execute(
                text("""
                INSERT INTO runs (workspace_id, name, status)
                SELECT id, 'Unknown status', 'bogus' FROM workspaces ORDER BY slug LIMIT 1
            """)
            )
