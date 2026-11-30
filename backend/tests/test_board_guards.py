"""The board arrangement chains only the database can refuse."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.artifact_graph_fixtures import (
    _INSERT_CITATION,
    _INSERT_ITEM,
    Graph,
    _write_graph,
)
from tests.artifact_graph_fixtures import (
    populated as populated,
)
from tests.migration_fixtures import (
    DIGEST,
    OTHER_DIGEST,
    _refused,
)
from tests.migration_fixtures import (
    migrated_engine as migrated_engine,
)

pytestmark = pytest.mark.integration


def test_direct_sql_refuses_wrong_board_item_chains(populated):
    engine, placement = populated
    other = Graph(placement.workspace_id, placement.chart.run_id, placement.chart.acquisition_id)
    other.principal_id = placement.principal_id
    with engine.begin() as connection:
        _write_graph(connection, other, dedup_key=OTHER_DIGEST)

    borrowed = {
        "id": uuid4(),
        "board_id": placement.board_id,
        "workspace_id": placement.workspace_id,
        "item_key": "borrowed",
        "position": 3,
        "artifact_id": other.artifact_id,
        "kind": "timeseries:v1",
        "binding": "pinned",
        "pinned_version_id": placement.chart.version_id,
        "pinned_materialization_id": placement.chart.materialization_id,
        "principal_id": placement.principal_id,
    }
    assert _refused(engine, str(_INSERT_ITEM), borrowed) == (
        "23503",
        "board_items_pinned_fkey",
    )

    moved = {
        **borrowed,
        "artifact_id": placement.chart.artifact_id,
        "pinned_version_id": other.version_id,
    }
    assert _refused(engine, str(_INSERT_ITEM), moved) == ("23503", "board_items_pinned_fkey")

    mislabelled = {
        **borrowed,
        "artifact_id": placement.chart.artifact_id,
        "kind": "markdown:v1",
        "binding": "current",
        "pinned_version_id": None,
        "pinned_materialization_id": None,
    }
    assert _refused(engine, str(_INSERT_ITEM), mislabelled) == (
        "23503",
        "board_items_artifact_fkey",
    )

    duplicate_key = {**borrowed, "item_key": "chart", "artifact_id": placement.chart.artifact_id}
    assert _refused(engine, str(_INSERT_ITEM), duplicate_key)[1] == "uq_board_items_key"

    duplicate_position = {
        **borrowed,
        "position": 1,
        "artifact_id": placement.chart.artifact_id,
    }
    assert _refused(engine, str(_INSERT_ITEM), duplicate_position)[1] == "uq_board_items_position"


def test_direct_sql_refuses_citations_that_do_not_name_same_board_evidence(populated):
    engine, placement = populated
    citation = {
        "id": uuid4(),
        "board_id": placement.board_id,
        "workspace_id": placement.workspace_id,
        "item_id": placement.narrative_item_id,
        "ordinal": 1,
        "evidence_item_key": "chart",
        "cited_artifact_id": placement.chart.artifact_id,
        "cited_version_id": placement.chart.version_id,
        "cited_materialization_id": placement.chart.materialization_id,
        "cited_payload_hash": DIGEST,
    }

    for changes, expected in (
        ({"evidence_item_key": "absent"}, ("23503", "board_citations_evidence_fkey")),
        (
            {"cited_artifact_id": placement.narrative.artifact_id},
            ("23503", "board_citations_evidence_fkey"),
        ),
        (
            {"item_id": placement.chart_item_id, "ordinal": 0},
            ("23503", "board_citations_item_fkey"),
        ),
        (
            {"cited_materialization_id": placement.narrative.materialization_id},
            ("23503", "board_citations_evidence_pin_fkey"),
        ),
        ({"cited_payload_hash": OTHER_DIGEST}, ("23514", None)),
    ):
        assert _refused(engine, str(_INSERT_CITATION), {**citation, **changes}) == expected


def test_direct_sql_refuses_an_item_placed_behind_the_count_a_board_declares(populated):
    """A board's declared item count is its own, so no item joins it without a revision."""
    engine, placement = populated
    other = Graph(placement.workspace_id, placement.chart.run_id, placement.chart.acquisition_id)
    other.principal_id = placement.principal_id
    with engine.begin() as connection:
        _write_graph(connection, other, dedup_key=OTHER_DIGEST)

    late = {
        "id": uuid4(),
        "board_id": placement.board_id,
        "workspace_id": placement.workspace_id,
        "item_key": "late",
        "position": 3,
        "artifact_id": other.artifact_id,
        "kind": "timeseries:v1",
        "binding": "current",
        "pinned_version_id": None,
        "pinned_materialization_id": None,
        "principal_id": placement.principal_id,
    }
    assert _refused(engine, str(_INSERT_ITEM), late) == ("23514", None)

    with engine.connect() as connection:
        connection.execute(
            text("DELETE FROM board_citations WHERE board_id = :id"),
            {"id": placement.board_id},
        )
        connection.execute(
            text("DELETE FROM board_items WHERE id = :id"),
            {"id": placement.chart_item_id},
        )
        with pytest.raises(IntegrityError) as removal:
            connection.commit()
    assert removal.value.orig.sqlstate == "23514"

    with engine.begin() as connection:
        connection.execute(_INSERT_ITEM, late)
        connection.execute(
            text(
                "UPDATE boards SET item_count = 3, record_revision = record_revision + 1"
                " WHERE id = :id"
            ),
            {"id": placement.board_id},
        )


def test_direct_sql_refuses_editing_a_board_outside_its_revision_rules(populated):
    engine, placement = populated

    assert _refused(engine, "DELETE FROM boards WHERE id = :id", {"id": placement.board_id}) == (
        "23514",
        None,
    )

    assert _refused(
        engine,
        "UPDATE boards SET title = 'Renamed' WHERE id = :id",
        {"id": placement.board_id},
    ) == ("23514", None)

    assert _refused(
        engine,
        "UPDATE boards SET record_revision = record_revision + 1,"
        " template_key = 'run-comparison' WHERE id = :id",
        {"id": placement.board_id},
    ) == ("23514", None)

    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE boards SET state = 'archived', archived_at = now(),"
                " record_revision = record_revision + 1 WHERE id = :id"
            ),
            {"id": placement.board_id},
        )
    assert _refused(
        engine,
        "UPDATE boards SET title = 'Renamed', record_revision = record_revision + 1 WHERE id = :id",
        {"id": placement.board_id},
    ) == ("23514", None)


def test_direct_sql_refuses_moving_an_item_or_editing_a_citation(populated):
    engine, placement = populated

    assert _refused(
        engine,
        "UPDATE board_items SET artifact_id = :artifact_id WHERE id = :id",
        {"artifact_id": placement.narrative.artifact_id, "id": placement.chart_item_id},
    ) == ("23514", None)

    assert _refused(
        engine,
        "UPDATE board_items SET origin = 'detached' WHERE id = :id",
        {"id": placement.chart_item_id},
    ) == ("23514", None)

    assert _refused(
        engine,
        "UPDATE board_citations SET evidence_item_key = 'narrative' WHERE id = :id",
        {"id": placement.citation_id},
    ) == ("23514", None)

    with engine.begin() as connection:
        connection.execute(
            text("UPDATE board_items SET position = 4, caption = 'Titer' WHERE id = :id"),
            {"id": placement.chart_item_id},
        )


def test_removing_an_item_keeps_its_artifact_and_every_pinned_dependency(populated):
    engine, placement = populated
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM board_citations WHERE board_id = :board_id"),
            {"board_id": placement.board_id},
        )
        connection.execute(
            text("DELETE FROM board_items WHERE id = :id"), {"id": placement.chart_item_id}
        )
        connection.execute(
            text(
                "UPDATE boards SET item_count = 1, record_revision = record_revision + 1"
                " WHERE id = :id"
            ),
            {"id": placement.board_id},
        )
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM artifacts WHERE id = :id"),
                {"id": placement.chart.artifact_id},
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM artifact_materializations WHERE artifact_id = :id"),
                {"id": placement.chart.artifact_id},
            ).scalar_one()
            == 1
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM artifact_dependencies WHERE manifest_id = :id"),
                {"id": placement.chart.manifest_id},
            ).scalar_one()
            == 2
        )

    assert _refused(
        engine,
        "DELETE FROM acquisitions WHERE id = :id",
        {"id": placement.chart.acquisition_id},
    ) == ("23503", "artifact_dependencies_acquisition_fkey")


_INSERT_ATTRIBUTED_BOARD = text(
    """
    INSERT INTO boards (
        id, workspace_id, title, mode, item_count,
        principal_id, principal_type, actor_name, credential_kind,
        session_id, credential_expires_at, api_key_fingerprint
    ) VALUES (
        :id, :workspace_id, 'Delegated board', 'document', 0,
        :principal_id, :principal_type, 'Bench agent', :credential_kind,
        :session_id, :credential_expires_at, :api_key_fingerprint
    )
    """
)


def test_a_board_records_the_same_credential_kinds_an_artifact_does(populated):
    """An agent that may publish an artifact under a delegation may also draft a board."""
    engine, placement = populated
    delegated = {
        "id": uuid4(),
        "workspace_id": placement.workspace_id,
        "principal_id": placement.principal_id,
        "principal_type": "user",
        "credential_kind": "delegated",
        "session_id": None,
        "credential_expires_at": datetime(2030, 1, 1, tzinfo=timezone.utc),
        "api_key_fingerprint": None,
    }
    with engine.begin() as connection:
        connection.execute(_INSERT_ATTRIBUTED_BOARD, delegated)
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT credential_kind FROM boards WHERE id = :id"), {"id": delegated["id"]}
            ).scalar_one()
            == "delegated"
        )

    assert _refused(
        engine,
        str(_INSERT_ATTRIBUTED_BOARD),
        {**delegated, "id": uuid4(), "session_id": uuid4()},
    ) == ("23514", "chk_boards_authority")

    assert _refused(
        engine,
        str(_INSERT_ATTRIBUTED_BOARD),
        {**delegated, "id": uuid4(), "credential_expires_at": None},
    ) == ("23514", "chk_boards_authority")
