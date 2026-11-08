"""Revision screening_running_20261108_01 keeps a stored orphan and refuses a new one."""

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _alembic, write_below_head
from tests.screening_fixtures import screening as screening
from tests.test_screening_running_attempt import RELEASE, admitted
from tests.test_set_based_inputs_migration import _refusal as refusal

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "archived_ws_member_20261108_01"
_ROWS = (
    "SELECT b.state, a.released_at IS NOT NULL FROM screening_import_batches AS b"
    " JOIN screening_import_attempts AS a ON a.batch_id = b.id WHERE b.id = :id"
)


def test_downgrade_allows_an_orphan_the_upgrade_keeps_but_no_writer_can_rewrite(
    screening, guarded_database
):
    _, engine, _ = screening
    batch_id = admitted(screening, claim=True)

    write_below_head(guarded_database, engine, PREVIOUS_REVISION, RELEASE, {"id": batch_id})

    with engine.connect() as connection:
        assert connection.execute(text(_ROWS), {"id": batch_id}).one() == ("running", True)
    assert refusal(
        engine,
        "UPDATE screening_import_batches SET state = 'running' WHERE id = :id",
        {"id": batch_id},
    ) == ("23514", f"running screening import batch {batch_id} has no open attempt")
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
