"""Revision recompute_live_20261107_01 admits a recompute batch that skipped a live pair."""

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _alembic, remove_analysis_plans_for_historical_fixture
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.response_fixtures import (
    _activate_plan,
    _recompute,
    _titer_selection,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "revocation_reasons_20261107_01"


def _state(engine):
    with engine.connect() as connection:
        return (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one(),
            connection.execute(
                text(
                    "SELECT admission_kind, job_count FROM response_job_batches ORDER BY created_at"
                )
            ).all(),
        )


@pytest.mark.parametrize("skipped", [False, True])
@pytest.mark.usefixtures("pre_balance_manifest_schema")
def test_downgrade_refuses_only_while_a_recompute_batch_skipped_a_pair(
    responses,
    guarded_database,
    migrated_engine,
    skipped,
):
    client, engine, _, catalogue = responses
    _activate_plan(engine, catalogue)
    experiment_id, selection, _ = _titer_selection(client, engine, catalogue)
    for _ in range(2 if skipped else 1):
        assert _recompute(client, experiment_id, selection).status_code == 202
    _, batches = _state(engine)
    assert batches == ([("recompute", 2), ("recompute", 0)] if skipped else [("recompute", 2)])
    # The response job kind revision refuses to downgrade while any response job exists.
    with migrated_engine.begin() as connection:
        connection.execute(text("DELETE FROM response_jobs"))
        connection.execute(text("DELETE FROM jobs WHERE kind = 'response'"))
    remove_analysis_plans_for_historical_fixture(guarded_database)
    head, _ = _state(engine)
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    if skipped:
        assert downgraded.returncode != 0
        assert "1 recompute batches skipped a live pair" in downgraded.stderr
        assert _state(engine) == (head, batches)
        return
    assert downgraded.returncode == 0, downgraded.stderr
    assert _state(engine) == (PREVIOUS_REVISION, batches)
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
