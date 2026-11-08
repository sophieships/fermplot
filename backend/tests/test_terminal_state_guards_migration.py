"""Revision terminal_guards_20261108_01 keeps every stored row and refuses moves out of a terminal state."""

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _alembic
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.test_set_based_inputs_migration import _refusal as refusal
from tests.test_terminal_state_guards import stored as stored

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "archived_board_kids_20261108_01"

_REASON = "UPDATE user_sessions SET revoked_reason = :reason WHERE id = :id"
_STATUS = "UPDATE {} SET status = :status WHERE id = :id"


def _rows(engine):
    with engine.connect() as connection:
        return [
            connection.execute(text(query)).all()
            for query in (
                "SELECT id, revoked_at, revoked_reason FROM user_sessions ORDER BY id",
                "SELECT id, status, reversed_by_action_id FROM curation_actions ORDER BY id",
                "SELECT id, status, decided_at FROM access_requests ORDER BY id",
            )
        ]


def upgrade_keeps_rows(guarded_database, engine):
    """Upgrade to head and check every guarded row reads as it did before."""
    written = _rows(engine)
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert _rows(engine) == written


def test_downgrade_reopens_terminal_rows_and_the_upgrade_keeps_what_was_written(
    guarded_database, stored
):
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with stored.engine.begin() as connection:
        connection.execute(text(_REASON), {"id": stored.revoked, "reason": "reuse_detected"})
        connection.execute(
            text(_STATUS.format("curation_actions")), {"id": stored.failed, "status": "applied"}
        )
        connection.execute(
            text(_STATUS.format("access_requests")),
            {"id": stored.requests["declined"], "status": "pending"},
        )
    upgrade_keeps_rows(guarded_database, stored.engine)
    assert refusal(stored.engine, _REASON, {"id": stored.revoked, "reason": "logout"}) == (
        "23514",
        f"user session {stored.revoked} is revoked",
    )
    assert refusal(
        stored.engine,
        "UPDATE curation_actions SET status = 'applied', reversed_by_action_id = NULL"
        " WHERE id = :id",
        {"id": stored.reversed},
    ) == ("23514", f"curation action {stored.reversed} cannot move from reversed to applied")
    approved = stored.requests["approved"]
    assert refusal(
        stored.engine,
        _STATUS.format("access_requests"),
        {"id": approved, "status": "pending"},
    ) == ("23514", f"access request {approved} cannot move from approved to pending")
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
