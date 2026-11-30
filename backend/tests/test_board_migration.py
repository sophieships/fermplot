"""Board upgrade over prior rows, and the board graph downgrade refused or completed."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.artifact_graph_fixtures import Graph, Placement, _place, _seed_domain, _write_graph
from tests.migration_fixtures import (
    OTHER_DIGEST,
    _alembic,
    _audit_rows,
    _refused,
)
from tests.migration_fixtures import (
    migration_database as migration_database,
)

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "artifact_graph_20260906_01"


def test_board_upgrade_preserves_prior_rows_and_admits_its_audit_target(migration_database):
    target, engine = migration_database
    previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
    assert previous.returncode == 0, previous.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))
        connection.execute(
            text(
                "INSERT INTO audit_logs (actor, action, target_type, target_id)"
                " VALUES ('Synthetic operator', 'create', 'artifact', :target_id)"
            ),
            {"target_id": str(graph.artifact_id)},
        )
    original = _audit_rows(engine)
    assert original

    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    checked = _alembic(target, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr

    assert _audit_rows(engine) == original
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM artifact_materializations WHERE id = :id"),
                {"id": graph.materialization_id},
            ).scalar_one()
            == 1
        )
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO audit_logs (actor, action, target_type, target_id)"
                " VALUES ('Synthetic operator', 'create', 'board', :target_id)"
            ),
            {"target_id": str(uuid4())},
        )
    assert _refused(
        engine,
        "INSERT INTO audit_logs (actor, action, target_type, target_id)"
        " VALUES ('Synthetic operator', 'create', 'board_item', :target_id)",
        {"target_id": str(uuid4())},
    ) == ("23514", "audit_logs_target_type_check")


def test_downgrading_a_populated_board_graph_is_refused_upfront(migration_database):
    """Nothing is dropped while a board or its audit history is still retained."""
    target, engine = migration_database
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO audit_logs (actor, action, target_type, target_id)"
                " VALUES ('Synthetic operator', 'create', 'board', :target_id)"
            ),
            {"target_id": str(uuid4())},
        )
    audited = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert audited.returncode != 0
    assert "restore a verified backup" in audited.stderr, audited.stderr
    with engine.connect() as connection:
        assert (
            connection.execute(text("SELECT to_regclass('public.boards')")).scalar_one() is not None
        )

    with engine.begin() as connection:
        connection.execute(text("DELETE FROM audit_logs WHERE target_type = 'board'"))
        domain = _seed_domain(connection)
        chart = _write_graph(connection, domain)
        narrative = Graph(domain.workspace_id, domain.run_id, domain.acquisition_id)
        narrative.principal_id = chart.principal_id
        _write_graph(connection, narrative, kind="markdown:v1", dedup_key=OTHER_DIGEST)
        placement = _place(connection, Placement(chart, narrative))
    populated = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert populated.returncode != 0
    assert "restore a verified backup" in populated.stderr, populated.stderr
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM board_items WHERE board_id = :id"),
                {"id": placement.board_id},
            ).scalar_one()
            == 2
        )


def test_downgrading_an_unused_board_graph_removes_every_object(migration_database):
    target, engine = migration_database
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    cleared = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert cleared.returncode == 0, cleared.stderr
    with engine.connect() as connection:
        for table in ("boards", "board_items", "board_citations"):
            assert (
                connection.execute(
                    text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}
                ).scalar_one()
                is None
            )
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM pg_proc WHERE proname = 'fermplot_guard_board_item_count'"
                )
            ).scalar_one()
            == 0
        )
    restored = _alembic(target, "upgrade", "head")
    assert restored.returncode == 0, restored.stderr
