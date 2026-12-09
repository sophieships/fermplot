"""Check the saved layout migration on active and archived boards."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from tests.artifact_fixtures import artifact_study as artifact_study
from tests.artifact_fixtures import series_study as series_study
from tests.artifact_graph_fixtures import _INSERT_ITEM, _seed_domain, _write_graph
from tests.migration_fixtures import _alembic, _refusal, prepared_target
from tests.report_publication_fixtures import _document, _place, _published
from tests.report_publication_fixtures import study as study

pytestmark = pytest.mark.integration

_FULL = {"width": "full", "page_break_before": False}
_RESTORED = {"row_span": 1, "column_span": 12}


def _place_item(connection, graph, *, archive):
    board_id = uuid4()
    connection.execute(
        text("""
            INSERT INTO boards (id, workspace_id, title, mode, item_count,
                               principal_id, principal_type, actor_name, credential_kind)
            VALUES (:id, :workspace, 'Titer review', 'document', 1,
                    :principal, 'user', 'Synthetic author', 'development')
        """),
        {"id": board_id, "workspace": graph.workspace_id, "principal": graph.principal_id},
    )
    connection.execute(
        _INSERT_ITEM,
        {
            "id": uuid4(),
            "board_id": board_id,
            "workspace_id": graph.workspace_id,
            "item_key": "chart",
            "position": 1,
            "artifact_id": graph.artifact_id,
            "kind": "timeseries:v1",
            "binding": "current",
            "pinned_version_id": None,
            "pinned_materialization_id": None,
            "principal_id": graph.principal_id,
        },
    )
    connection.execute(
        text("""UPDATE board_items SET layout = '{"row_span": 3, "column_span": 6}'
                WHERE board_id = :id"""),
        {"id": board_id},
    )
    if archive:
        connection.execute(
            text("""UPDATE boards SET state = 'archived', archived_at = now(), record_revision = 2
                    WHERE id = :id"""),
            {"id": board_id},
        )
    return board_id


def test_item_layout_round_trip_preserves_board_order_and_archive_guards(guarded_database):
    previous = "rebuild_deletions_20261208"
    target = prepared_target(guarded_database, "board_layout", previous)
    engine = create_engine(target.migration_database_url)
    items = text("""
        SELECT b.state, i.position, i.layout
        FROM board_items i JOIN boards b ON b.id = i.board_id ORDER BY b.state
    """)
    rename = "UPDATE boards SET title = 'Titer', record_revision = 3 WHERE id = :id"
    try:
        with engine.begin() as connection:
            graph = _write_graph(connection, _seed_domain(connection))
            active_id = _place_item(connection, graph, archive=False)
            archived_id = _place_item(connection, graph, archive=True)

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.begin() as connection:
            assert connection.execute(items).all() == [("active", 1, _FULL), ("archived", 1, _FULL)]
            assert connection.execute(text(rename), {"id": active_id}).rowcount == 1
        assert _refusal(engine, rename, {"id": archived_id}) == (
            "23514",
            f"board {archived_id} is archived",
        )

        downgraded = _alembic(target, "downgrade", previous)
        assert downgraded.returncode == 0, downgraded.stderr
        with engine.connect() as connection:
            assert connection.execute(text("SELECT mode FROM boards")).scalars().all() == [
                "document",
                "document",
            ]
            assert connection.execute(items).all() == [
                ("active", 1, _RESTORED),
                ("archived", 1, _RESTORED),
            ]

        upgraded = _alembic(target, "upgrade", "head")
        assert upgraded.returncode == 0, upgraded.stderr
        with engine.connect() as connection:
            assert connection.execute(items).all() == [("active", 1, _FULL), ("archived", 1, _FULL)]
    finally:
        engine.dispose()


def test_a_published_edition_keeps_its_layout_and_digest_through_a_round_trip(
    study, guarded_database
):
    pins = _document(study)
    _place(study, pins)
    publication_id = _published(study, pins).json()["result"]["id"]
    path = f"/api/report-publications/{publication_id}"
    before = study.client.get(path)
    assert before.status_code == 200, before.text

    downgraded = _alembic(guarded_database, "downgrade", "rebuild_deletions_20261208")
    assert downgraded.returncode == 0, downgraded.stderr
    upgraded = _alembic(guarded_database, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr

    restored = study.client.get(path)
    assert restored.status_code == 200, restored.text
    assert restored.json() == before.json()
