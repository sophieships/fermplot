"""Populated board upgrade and the arrangement chains only the database can refuse."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.test_database import reset_test_database
from tests.test_artifact_graph_migration import (
    DIGEST,
    OTHER_DIGEST,
    Graph,
    _refused,
    _seed_domain,
    _write_graph,
)
from tests.test_schema_baseline import _alembic

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "artifact_graph_20260906_01"

_INSERT_BOARD = text(
    """
    INSERT INTO boards (
        id, workspace_id, title, mode, item_count,
        principal_id, principal_type, actor_name, credential_kind
    ) VALUES (
        :id, :workspace_id, :title, :mode, :item_count,
        :principal_id, 'user', 'Synthetic author', 'development'
    )
    """
)
_INSERT_ITEM = text(
    """
    INSERT INTO board_items (
        id, board_id, workspace_id, item_key, position, artifact_id, kind, binding,
        pinned_version_id, pinned_materialization_id, origin,
        principal_id, principal_type, actor_name, credential_kind
    ) VALUES (
        :id, :board_id, :workspace_id, :item_key, :position, :artifact_id, :kind, :binding,
        :pinned_version_id, :pinned_materialization_id, 'manual',
        :principal_id, 'user', 'Synthetic author', 'development'
    )
    """
)
_INSERT_CITATION = text(
    """
    INSERT INTO board_citations (
        id, board_id, workspace_id, item_id, narrative_kind, ordinal, evidence_item_key,
        cited_artifact_id, cited_version_id, cited_materialization_id, cited_payload_hash
    ) VALUES (
        :id, :board_id, :workspace_id, :item_id, 'markdown:v1', :ordinal, :evidence_item_key,
        :cited_artifact_id, :cited_version_id, :cited_materialization_id, :cited_payload_hash
    )
    """
)


class Placement:
    """One board carrying a pinned chart item and a narrative that cites it."""

    def __init__(self, chart, narrative):
        self.chart = chart
        self.narrative = narrative
        self.workspace_id = chart.workspace_id
        self.principal_id = chart.principal_id
        self.board_id = uuid4()
        self.chart_item_id = uuid4()
        self.narrative_item_id = uuid4()
        self.citation_id = uuid4()


def _place(connection, placement):
    connection.execute(
        _INSERT_BOARD,
        {
            "id": placement.board_id,
            "workspace_id": placement.workspace_id,
            "title": "Synthetic board",
            "mode": "document",
            "item_count": 2,
            "principal_id": placement.principal_id,
        },
    )
    connection.execute(
        _INSERT_ITEM,
        {
            "id": placement.chart_item_id,
            "board_id": placement.board_id,
            "workspace_id": placement.workspace_id,
            "item_key": "chart",
            "position": 1,
            "artifact_id": placement.chart.artifact_id,
            "kind": "timeseries:v1",
            "binding": "pinned",
            "pinned_version_id": placement.chart.version_id,
            "pinned_materialization_id": placement.chart.materialization_id,
            "principal_id": placement.principal_id,
        },
    )
    connection.execute(
        _INSERT_ITEM,
        {
            "id": placement.narrative_item_id,
            "board_id": placement.board_id,
            "workspace_id": placement.workspace_id,
            "item_key": "narrative",
            "position": 2,
            "artifact_id": placement.narrative.artifact_id,
            "kind": "markdown:v1",
            "binding": "current",
            "pinned_version_id": None,
            "pinned_materialization_id": None,
            "principal_id": placement.principal_id,
        },
    )
    connection.execute(
        _INSERT_CITATION,
        {
            "id": placement.citation_id,
            "board_id": placement.board_id,
            "workspace_id": placement.workspace_id,
            "item_id": placement.narrative_item_id,
            "ordinal": 0,
            "evidence_item_key": "chart",
            "cited_artifact_id": placement.chart.artifact_id,
            "cited_version_id": placement.chart.version_id,
            "cited_materialization_id": placement.chart.materialization_id,
            "cited_payload_hash": DIGEST,
        },
    )
    return placement


@pytest.fixture
def upgraded(guarded_database):
    target = guarded_database.for_sibling_database(f"{guarded_database.target.database}_board")
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


@pytest.fixture
def populated(upgraded):
    """A board carrying one pinned chart and one narrative that cites it."""
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        domain = _seed_domain(connection)
        chart = _write_graph(connection, domain)
        narrative = Graph(domain.workspace_id, domain.run_id, domain.acquisition_id)
        narrative.principal_id = chart.principal_id
        _write_graph(connection, narrative, kind="markdown:v1", dedup_key=OTHER_DIGEST)
        placement = _place(connection, Placement(chart, narrative))
    return engine, placement


def test_board_upgrade_preserves_prior_rows_and_admits_its_audit_target(upgraded):
    target, engine = upgraded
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
    with engine.connect() as connection:
        original = connection.execute(
            text("SELECT id, row_hash, prev_hash FROM audit_logs ORDER BY id")
        ).all()
    assert original

    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    checked = _alembic(target, "check")
    assert checked.returncode == 0, checked.stdout + checked.stderr

    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT id, row_hash, prev_hash FROM audit_logs ORDER BY id")
            ).all()
            == original
        )
        assert connection.execute(
            text("SELECT count(*) FROM artifact_materializations WHERE id = :id"),
            {"id": graph.materialization_id},
        ).scalar_one() == 1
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

    assert _refused(
        engine, str(_INSERT_CITATION), {**citation, "evidence_item_key": "absent"}
    ) == ("23503", "board_citations_evidence_fkey")

    assert _refused(
        engine,
        str(_INSERT_CITATION),
        {**citation, "cited_artifact_id": placement.narrative.artifact_id},
    ) == ("23503", "board_citations_evidence_fkey")

    assert _refused(
        engine,
        str(_INSERT_CITATION),
        {**citation, "item_id": placement.chart_item_id, "ordinal": 0},
    ) == ("23503", "board_citations_item_fkey")

    assert _refused(
        engine,
        str(_INSERT_CITATION),
        {**citation, "cited_materialization_id": placement.narrative.materialization_id},
    ) == ("23503", "board_citations_evidence_pin_fkey")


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

    with pytest.raises(IntegrityError) as removal:
        with engine.begin() as connection:
            connection.execute(
                text("DELETE FROM board_citations WHERE board_id = :id"),
                {"id": placement.board_id},
            )
            connection.execute(
                text("DELETE FROM board_items WHERE id = :id"),
                {"id": placement.chart_item_id},
            )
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


def test_direct_sql_refuses_a_citation_whose_digest_is_not_its_evidence(populated):
    """A citation's frozen digest is the pinned materialization's, not a claim about it."""
    engine, placement = populated
    assert _refused(
        engine,
        str(_INSERT_CITATION),
        {
            "id": uuid4(),
            "board_id": placement.board_id,
            "workspace_id": placement.workspace_id,
            "item_id": placement.narrative_item_id,
            "ordinal": 1,
            "evidence_item_key": "chart",
            "cited_artifact_id": placement.chart.artifact_id,
            "cited_version_id": placement.chart.version_id,
            "cited_materialization_id": placement.chart.materialization_id,
            "cited_payload_hash": OTHER_DIGEST,
        },
    ) == ("23514", None)


def test_direct_sql_refuses_editing_a_board_outside_its_revision_rules(populated):
    engine, placement = populated

    assert _refused(
        engine, "DELETE FROM boards WHERE id = :id", {"id": placement.board_id}
    ) == ("23514", None)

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
        "UPDATE boards SET title = 'Renamed', record_revision = record_revision + 1"
        " WHERE id = :id",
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
        assert connection.execute(
            text("SELECT count(*) FROM artifacts WHERE id = :id"),
            {"id": placement.chart.artifact_id},
        ).scalar_one() == 1
        assert connection.execute(
            text("SELECT count(*) FROM artifact_materializations WHERE artifact_id = :id"),
            {"id": placement.chart.artifact_id},
        ).scalar_one() == 1
        assert connection.execute(
            text("SELECT count(*) FROM artifact_dependencies WHERE manifest_id = :id"),
            {"id": placement.chart.manifest_id},
        ).scalar_one() == 2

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
        assert connection.execute(
            text("SELECT credential_kind FROM boards WHERE id = :id"), {"id": delegated["id"]}
        ).scalar_one() == "delegated"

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


def test_downgrading_a_populated_board_graph_is_refused_upfront(upgraded):
    """Nothing is dropped while a board or its audit history is still retained."""
    target, engine = upgraded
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
        assert connection.execute(
            text("SELECT to_regclass('public.boards')")
        ).scalar_one() is not None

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
        assert connection.execute(
            text("SELECT count(*) FROM board_items WHERE board_id = :id"),
            {"id": placement.board_id},
        ).scalar_one() == 2


def test_downgrading_an_unused_board_graph_removes_every_object(upgraded):
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    cleared = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert cleared.returncode == 0, cleared.stderr
    with engine.connect() as connection:
        for table in ("boards", "board_items", "board_citations"):
            assert connection.execute(
                text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}
            ).scalar_one() is None
        assert connection.execute(
            text(
                "SELECT count(*) FROM pg_proc"
                " WHERE proname = 'fermplot_guard_board_item_count'"
            )
        ).scalar_one() == 0
    restored = _alembic(target, "upgrade", "head")
    assert restored.returncode == 0, restored.stderr
