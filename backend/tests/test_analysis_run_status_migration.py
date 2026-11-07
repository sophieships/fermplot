"""Revision analysis_status_20261107_01 checks the analysis run status vocabulary."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.migration_fixtures import _alembic, _refused, prepared_target
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "link_generation_20261107_01"
STATUS_REVISION = "analysis_status_20261107_01"

_INSERT = (
    "INSERT INTO analysis_runs (id, workspace_id, analysis_type, method_version, status) "
    "SELECT :id, id, 'growth_rate', 'legacy:v1', :status FROM workspaces ORDER BY slug LIMIT 1"
)
_REFUSED = ("23514", "chk_analysis_runs_status")


def test_completed_runs_survive_the_upgrade_and_another_status_is_refused(guarded_database):
    target = prepared_target(guarded_database, "analysis_status", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    try:
        completed = uuid4()
        with engine.begin() as connection:
            connection.execute(text(_INSERT), {"id": completed, "status": "completed"})

        upgrade = _alembic(target, "upgrade", STATUS_REVISION)
        assert upgrade.returncode == 0, upgrade.stderr
        with engine.connect() as connection:
            assert connection.execute(text("SELECT id, status FROM analysis_runs")).all() == [
                (completed, "completed")
            ]
        assert _refused(engine, _INSERT, {"id": uuid4(), "status": "failed"}) == _REFUSED

        downgrade = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgrade.returncode == 0, downgrade.stderr
        again = _alembic(target, "upgrade", STATUS_REVISION)
        assert again.returncode == 0, again.stderr
    finally:
        engine.dispose()


@pytest.mark.parametrize("status", ["failed", "running", "Completed", ""])
def test_the_database_refuses_an_analysis_run_status_outside_the_vocabulary(
    migrated_engine, status
):
    assert _refused(migrated_engine, _INSERT, {"id": uuid4(), "status": status}) == _REFUSED
