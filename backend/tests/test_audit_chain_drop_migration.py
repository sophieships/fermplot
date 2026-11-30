"""Revision audit_chain_drop_20261109_01 keeps every audit row in both directions."""

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _alembic, _audit_rows
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "screening_running_20261108_01"
_INSERT = text(
    "INSERT INTO audit_logs (actor, action, target_type, target_id)"
    " VALUES ('Synthetic operator', 'update', 'run', :target_id)"
)
_BROKEN_LINKS = text(
    """
    SELECT count(*) FROM (
        SELECT row_hash, prev_hash, lag(row_hash) OVER (ORDER BY id) AS prior_hash,
            audit_log_compute_hash_v2(event_time, actor, action, target_type, target_id,
                before_json, after_json, request_id, ip_address, user_agent,
                workspace_id, prev_hash) AS expected_hash
        FROM audit_logs
    ) AS chain
    WHERE row_hash IS DISTINCT FROM expected_hash OR prev_hash IS DISTINCT FROM prior_hash
    """
)


def test_downgrade_rebuilds_a_verifiable_chain_and_the_upgrade_keeps_every_row(
    guarded_database, migrated_engine
):
    with migrated_engine.begin() as connection:
        for index in range(3):
            connection.execute(_INSERT, {"target_id": f"before-{index}"})

    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with migrated_engine.begin() as connection:
        connection.execute(_INSERT, {"target_id": "while-chained"})
    with migrated_engine.connect() as connection:
        assert connection.execute(_BROKEN_LINKS).scalar_one() == 0
        head = connection.execute(
            text("SELECT latest_audit_id FROM audit_chain_head WHERE id = 1")
        ).scalar_one()
        assert head == connection.execute(text("SELECT max(id) FROM audit_logs")).scalar_one()
    chained = _audit_rows(migrated_engine)
    assert [row.target_id for row in chained] == [
        "before-0",
        "before-1",
        "before-2",
        "while-chained",
    ]

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert _audit_rows(migrated_engine) == chained
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
