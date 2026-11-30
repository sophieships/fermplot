"""Revision archived_board_kids_20261108_01 keeps stored boards and freezes archived children."""

import pytest
from sqlalchemy import text

from tests.artifact_graph_fixtures import populated as populated
from tests.migration_fixtures import _alembic
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.test_archived_board_children import CAPTION, archive, refusal

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "response_count_20261107_01"


def _stored_children(engine, board_id):
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT i.id, i.caption, i.layout, c.id FROM board_items i"
                " LEFT JOIN board_citations c ON c.item_id = i.id"
                " WHERE i.board_id = :id ORDER BY i.position"
            ),
            {"id": board_id},
        ).all()


def test_downgrade_reopens_archived_items_and_the_upgrade_keeps_what_was_written(
    guarded_database, populated
):
    engine, placement = populated
    archive(engine, placement.board_id)
    edit = {"id": placement.chart_item_id}
    assert refusal(engine, CAPTION, edit)[0] == "23514"

    downgraded = _alembic(guarded_database, "downgrade", PREVIOUS_REVISION)
    assert downgraded.returncode == 0, downgraded.stderr
    with engine.begin() as connection:
        connection.execute(text(CAPTION), edit)
    written = _stored_children(engine, placement.board_id)

    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr
    assert _stored_children(engine, placement.board_id) == written
    assert refusal(engine, CAPTION, edit) == (
        "23514",
        f"board {placement.board_id} is archived",
    )
    checked = _alembic(guarded_database, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr
