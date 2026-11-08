"""Revision guard_allowlists_20261108_01 keeps every stored row and refuses unlisted targets."""

import pytest

from tests.test_terminal_state_guards_migration import _alembic, refusal, upgrade_keeps_rows
from tests.test_terminal_state_guards_migration import migrated_engine as migrated_engine
from tests.test_terminal_state_guards_migration import stored as stored

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "queued_cancel_20261108_01"

_STATUS = "UPDATE {} SET status = :status WHERE id = :id"


def _unlisted(stored):
    return [
        refusal(
            stored.engine,
            _STATUS.format(table),
            {"id": row, "status": "superseded"},
        )
        for table, row in (
            ("curation_actions", stored.applied),
            ("access_requests", stored.requests["pending"]),
        )
    ]


def test_downgrade_restores_the_refused_pairs_and_the_upgrade_keeps_every_row(
    guarded_database, stored
):
    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    assert [message for _, message in _unlisted(stored)] == [
        f'new row for relation "{table}" violates check constraint "chk_{table}_status"'
        for table in ("curation_actions", "access_requests")
    ]
    declined = stored.requests["declined"]
    assert refusal(
        stored.engine, _STATUS.format("access_requests"), {"id": declined, "status": "pending"}
    ) == ("23514", f"access request {declined} is already declined")
    upgrade_keeps_rows(guarded_database, stored.engine)
    assert _unlisted(stored) == [
        ("23514", f"curation action {stored.applied} cannot move from applied to superseded"),
        (
            "23514",
            f"access request {stored.requests['pending']} cannot move from pending to superseded",
        ),
    ]
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
