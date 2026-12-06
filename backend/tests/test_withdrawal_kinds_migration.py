"""Existing withdrawals are classified without changing their sample data."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration


def test_upgrade_and_downgrade_keep_the_original_sample(guarded_database):
    previous = "response_input_digests_20261206"
    target = prepared_target(guarded_database, "withdrawal_kinds", previous)
    engine = create_engine(target.migration_database_url)
    ids = {"run": uuid4(), "sample": uuid4()}
    try:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO runs (id, workspace_id, name) "
                    "SELECT :run, id, 'Sample migration' FROM workspaces ORDER BY slug LIMIT 1"
                ),
                ids,
            )
            db.execute(
                text(
                    "INSERT INTO samples (id, run_id, sample_code, sample_time_hours, volume_ml) "
                    "VALUES (:sample, :run, 'S-1', 2, 60)"
                ),
                ids,
            )

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as db:
            kind, origin = db.execute(
                text("SELECT withdrawal_kind, kind_origin FROM samples WHERE id = :sample"), ids
            ).one()
        assert kind == "analytical_sample"
        assert origin == {
            "kind": "default_rule",
            "rule_id": "withdrawal_kind_default",
            "version": 1,
        }

        with pytest.raises(IntegrityError), engine.begin() as db:
            db.execute(
                text("UPDATE samples SET withdrawal_kind = 'partial_harvest' WHERE id = :sample"),
                ids,
            )
        with pytest.raises(IntegrityError), engine.begin() as db:
            db.execute(
                text("""UPDATE samples SET kind_origin = '{"kind":"person"}' WHERE id = :sample"""),
                ids,
            )

        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as db:
            assert db.execute(
                text(
                    "SELECT sample_code, sample_time_hours, volume_ml FROM samples WHERE id = :sample"
                ),
                ids,
            ).one() == ("S-1", 2, 60)
    finally:
        engine.dispose()
