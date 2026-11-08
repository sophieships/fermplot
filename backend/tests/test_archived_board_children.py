"""An archived board refuses every edit to its items and citation pins at the database."""

from threading import Thread
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.artifact_fixtures import series_study as series_study
from tests.database_synchronization import wait_for_blocked_session
from tests.migration_fixtures import migrated_engine as migrated_engine
from tests.test_board_migration import _INSERT_ITEM
from tests.test_board_migration import populated as populated
from tests.test_boards_api import _cited_board, _etag

pytestmark = [pytest.mark.integration, pytest.mark.core]

ARCHIVE = (
    "UPDATE boards SET state = 'archived', archived_at = now(),"
    " record_revision = record_revision + 1 WHERE id = :id"
)
CAPTION = "UPDATE board_items SET caption = 'Renamed' WHERE id = :id"
SECOND_CITATION = (
    "INSERT INTO board_citations (id, board_id, workspace_id, item_id, narrative_kind,"
    " ordinal, evidence_item_key, cited_artifact_id, cited_version_id,"
    " cited_materialization_id, cited_payload_hash)"
    " SELECT :new_id, board_id, workspace_id, item_id, narrative_kind, ordinal + 1,"
    " evidence_item_key, cited_artifact_id, cited_version_id, cited_materialization_id,"
    " cited_payload_hash FROM board_citations WHERE id = :id"
)


def archive(engine, board_id):
    """Archive one board the way its own command does, touching no item or citation."""
    with engine.begin() as connection:
        connection.execute(text(ARCHIVE), {"id": board_id})


def refusal(engine, statement, parameters):
    """Run one statement in its own transaction and return its SQLSTATE and message."""
    with pytest.raises(IntegrityError) as error:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters)
    return error.value.orig.sqlstate, error.value.orig.diag.message_primary


def test_an_archived_board_refuses_the_item_and_citation_edits_an_active_one_takes(populated):
    engine, placement = populated
    writes = [
        (CAPTION, {"id": placement.chart_item_id}),
        (
            "UPDATE board_items SET layout = '{\"column_span\": 6}' WHERE id = :id",
            {"id": placement.chart_item_id},
        ),
        ("UPDATE board_items SET position = 4 WHERE id = :id", {"id": placement.chart_item_id}),
        (SECOND_CITATION, {"new_id": uuid4(), "id": placement.citation_id}),
        ("DELETE FROM board_citations WHERE id = :id", {"id": placement.citation_id}),
    ]
    for statement, parameters in writes:
        with engine.connect() as connection:
            assert connection.execute(text(statement), parameters).rowcount == 1
            connection.rollback()

    archive(engine, placement.board_id)
    archived = ("23514", f"board {placement.board_id} is archived")
    for statement, parameters in writes:
        assert refusal(engine, statement, parameters) == archived
    assert refusal(
        engine,
        "UPDATE board_citations SET evidence_item_key = 'narrative' WHERE id = :id",
        {"id": placement.citation_id},
    ) == archived


def test_an_archived_board_refuses_an_item_joining_or_leaving_it_at_once(populated):
    engine, placement = populated
    archive(engine, placement.board_id)
    archived = ("23514", f"board {placement.board_id} is archived")

    assert refusal(
        engine, "DELETE FROM board_items WHERE id = :id", {"id": placement.chart_item_id}
    ) == archived
    assert refusal(
        engine,
        str(_INSERT_ITEM),
        {
            "id": uuid4(),
            "board_id": placement.board_id,
            "workspace_id": placement.workspace_id,
            "item_key": "late",
            "position": 3,
            "artifact_id": placement.chart.artifact_id,
            "kind": "timeseries:v1",
            "binding": "current",
            "pinned_version_id": None,
            "pinned_materialization_id": None,
            "principal_id": placement.principal_id,
        },
    ) == archived


def test_an_item_edit_waiting_on_an_archive_is_refused_once_the_archive_commits(populated):
    engine, placement = populated
    outcome: list = []

    def edit():
        try:
            with engine.begin() as connection:
                connection.execute(text(CAPTION), {"id": placement.chart_item_id})
        except IntegrityError as error:
            outcome.append(error.orig.diag.message_primary)
        else:
            outcome.append("committed")

    writer = Thread(target=edit)
    with Session(engine) as archiver:
        archiver.execute(text(ARCHIVE), {"id": placement.board_id})
        writer.start()
        try:
            wait_for_blocked_session(archiver)
            archiver.commit()
        finally:
            writer.join(60)

    assert outcome == [f"board {placement.board_id} is archived"]


def test_an_archive_waits_for_an_item_edit_already_in_flight(populated):
    engine, placement = populated
    archiver = Thread(target=archive, args=(engine, placement.board_id))
    with Session(engine) as editor:
        editor.execute(text(CAPTION), {"id": placement.chart_item_id})
        archiver.start()
        try:
            wait_for_blocked_session(editor)
            editor.commit()
        finally:
            archiver.join(60)

    with engine.connect() as connection:
        assert connection.execute(
            text(
                "SELECT b.state, i.caption FROM boards b JOIN board_items i ON i.board_id = b.id"
                " WHERE i.id = :id"
            ),
            {"id": placement.chart_item_id},
        ).one() == ("archived", "Renamed")


def test_the_archive_command_freezes_a_cited_board_it_preserves(series_study):
    board_id, _chart_id, _narrative_id, _evidence = _cited_board(series_study)
    archived = series_study.client.post(
        f"/api/boards/{board_id}/archive",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(series_study, board_id)},
    )
    assert archived.status_code == 200, archived.text

    with series_study.engine.connect() as connection:
        item_id = connection.execute(
            text("SELECT id FROM board_items WHERE board_id = :id AND item_key = 'chart'"),
            {"id": board_id},
        ).scalar_one()
        assert connection.execute(
            text("SELECT count(*) FROM board_citations WHERE board_id = :id"), {"id": board_id}
        ).scalar_one() == 1
    assert refusal(series_study.engine, CAPTION, {"id": item_id}) == (
        "23514",
        f"board {board_id} is archived",
    )
