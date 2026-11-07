"""Revision experiment_guard_20261107_01 keeps every stored status and refuses undeclared moves."""

import pytest
from sqlalchemy import create_engine, text

from app.core.experiment_status import ExperimentStatus
from tests.migration_fixtures import _alembic, _refused, prepared_target

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "analysis_status_20261107_01"
REVISION = "experiment_guard_20261107_01"


def _seed(connection):
    workspace_id = connection.execute(
        text("INSERT INTO workspaces (slug, name) VALUES ('guard', 'Guard') RETURNING id")
    ).scalar_one()
    return {
        status: connection.execute(
            text(
                "INSERT INTO experiments (workspace_id, name, status, legacy_status, "
                "archived_from_status) VALUES (:workspace, 'guard', :status, :legacy, :prior) "
                "RETURNING id"
            ),
            {
                "workspace": workspace_id,
                "status": status,
                "legacy": "prototype" if status == ExperimentStatus.LEGACY else None,
                "prior": "completed" if status == ExperimentStatus.ARCHIVED else None,
            },
        ).scalar_one()
        for status in ExperimentStatus
    }


def _statuses(engine):
    with engine.connect() as connection:
        return {
            row.id: row.status
            for row in connection.execute(text("SELECT id, status FROM experiments"))
        }


def test_stored_statuses_survive_and_only_the_upgrade_refuses_an_undeclared_move(guarded_database):
    target = prepared_target(guarded_database, "experiment_status_guard", PREVIOUS_REVISION)
    engine = create_engine(target.migration_database_url)
    skip_start = "UPDATE experiments SET status = 'completed' WHERE id = :id"
    try:
        with engine.begin() as connection:
            experiments = _seed(connection)

        upgraded = _alembic(target, "upgrade", REVISION)
        assert upgraded.returncode == 0, upgraded.stderr

        assert _statuses(engine) == {row: status for status, row in experiments.items()}
        assert _refused(engine, skip_start, {"id": experiments["planned"]})[0] == "23514"

        downgraded = _alembic(target, "downgrade", PREVIOUS_REVISION)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.begin() as connection:
            connection.execute(text(skip_start), {"id": experiments["planned"]})
        assert _statuses(engine)[experiments["planned"]] == "completed"
    finally:
        engine.dispose()
