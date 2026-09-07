"""Populated publication upgrade and the pin chains only the database can refuse."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.test_database import reset_test_database
from tests.test_artifact_graph_migration import (
    DIGEST,
    Graph,
    _INSERT_MATERIALIZATION,
    _INSERT_VERSION,
    _seed_domain,
    _write_graph,
)
from tests.test_schema_baseline import _alembic

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "report_exports_20260906_01"
OTHER_DIGEST = "b" * 64

_INSERT_RECEIPT = text(
    """
    INSERT INTO command_receipts (
        id, workspace_id, principal_id, principal_type, operation, idempotency_key,
        request_hash, status_code, result_kind, result_id, result_record_revision
    ) VALUES (
        :id, :workspace_id, :principal_id, 'user', 'reports.publish', :key,
        :request_hash, 201, 'report_publication', :publication_id, 1
    )
    """
)
_INSERT_PUBLICATION = text(
    """
    INSERT INTO report_publications (
        id, workspace_id, board_id, board_revision, edition_number, title, mode,
        item_count, chart_panel_count, retained_point_count, catalogue_epoch,
        manifest, manifest_bytes, manifest_hash, renderer_profile,
        acknowledged_narrative, acknowledged_sources, acknowledged_warnings, acknowledged_pins,
        principal_id, principal_type, actor_name, credential_kind, session_id,
        credential_expires_at, api_key_fingerprint, receipt_id, published_at
    ) VALUES (
        :id, :workspace_id, :board_id, 3, :edition, 'Synthetic edition', 'document',
        1, 1, 3, 0,
        '{"schema_version": 1}', 21, :manifest_hash, 'publication-v1',
        true, true, true, :acknowledged_pins,
        :principal_id, :principal_type, 'Synthetic publisher', :credential_kind, NULL,
        NULL, :fingerprint, :receipt_id, now()
    )
    """
)
_INSERT_ITEM = text(
    """
    INSERT INTO report_publication_items (
        publication_id, ordinal, workspace_id, item_key, artifact_id, version_id,
        materialization_id, input_manifest_id, kind, definition_hash, payload_hash,
        presentation_hash, input_vector_hash, payload_bytes, retained_point_count
    ) VALUES (
        :publication_id, :ordinal, :workspace_id, :item_key, :artifact_id, :version_id,
        :materialization_id, :manifest_id, :kind, :digest, :digest,
        :digest, :digest, 34, 3
    )
    """
)
_INSERT_CITATION = text(
    """
    INSERT INTO report_publication_citations (
        publication_id, narrative_item_key, ordinal, workspace_id, evidence_item_key,
        cited_artifact_id, cited_version_id, cited_materialization_id, cited_payload_hash
    ) VALUES (
        :publication_id, :narrative_key, 0, :workspace_id, :evidence_key,
        :artifact_id, :version_id, :materialization_id, :digest
    )
    """
)


class Edition:
    """Identities of one edition, its receipt and its first pinned item."""

    def __init__(self, graph: Graph):
        self.graph = graph
        self.id = uuid4()
        self.receipt_id = uuid4()
        self.board_id = uuid4()


def _write_edition(connection, graph, *, edition=1, principal_type="user",
                   credential_kind="development", fingerprint=None, acknowledged_pins=True,
                   board_workspace_id=None):
    """Insert one receipt, one edition and its single pin in the caller's transaction."""
    published = Edition(graph)
    connection.execute(
        text("""INSERT INTO boards
            (id, workspace_id, title, mode, state, record_revision, item_count,
             principal_id, principal_type, actor_name, credential_kind)
            VALUES (:id, :workspace, 'Synthetic board', 'document', 'active', 3, 0,
                    :principal, 'user', 'Synthetic publisher', 'development')"""),
        {"id": published.board_id, "workspace": graph.workspace_id if board_workspace_id is None else board_workspace_id,
         "principal": graph.principal_id},
    )
    connection.execute(
        _INSERT_RECEIPT,
        {
            "id": published.receipt_id,
            "workspace_id": graph.workspace_id,
            "principal_id": graph.principal_id,
            "key": uuid4().hex,
            "request_hash": DIGEST,
            "publication_id": published.id,
        },
    )
    connection.execute(
        _INSERT_PUBLICATION,
        {
            "id": published.id,
            "workspace_id": graph.workspace_id,
            "board_id": published.board_id,
            "edition": edition,
            "manifest_hash": DIGEST,
            "acknowledged_pins": acknowledged_pins,
            "principal_id": graph.principal_id,
            "principal_type": principal_type,
            "credential_kind": credential_kind,
            "fingerprint": fingerprint,
            "receipt_id": published.receipt_id,
        },
    )
    connection.execute(
        _INSERT_ITEM,
        {
            "publication_id": published.id,
            "ordinal": 0,
            "workspace_id": graph.workspace_id,
            "item_key": "chart",
            "artifact_id": graph.artifact_id,
            "version_id": graph.version_id,
            "materialization_id": graph.materialization_id,
            "manifest_id": graph.manifest_id,
            "kind": "timeseries:v1",
            "digest": DIGEST,
        },
    )
    return published


def _refused(engine, statement, parameters=None):
    """Run one statement in its own transaction and return the SQLSTATE it was refused with."""
    with pytest.raises(IntegrityError) as error:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters or {})
    return error.value.orig.sqlstate, error.value.orig.diag.constraint_name


def _refused_write(engine, writer):
    with pytest.raises(IntegrityError) as error:
        with engine.begin() as connection:
            writer(connection)
    return error.value.orig.sqlstate, error.value.orig.diag.constraint_name


@pytest.fixture
def upgraded(guarded_database):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_publication"
    )
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


def test_publication_upgrade_preserves_prior_rows_and_admits_its_audit_target(upgraded):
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
            text("SELECT payload_hash FROM artifact_materializations WHERE id = :id"),
            {"id": graph.materialization_id},
        ).scalar_one() == DIGEST
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO audit_logs (actor, action, target_type, target_id)"
                " VALUES ('Synthetic operator', 'create', 'report_publication', :target_id)"
            ),
            {"target_id": str(uuid4())},
        )
        _write_edition(connection, graph)
    state, constraint = _refused(
        engine,
        "INSERT INTO audit_logs (actor, action, target_type, target_id)"
        " VALUES ('Synthetic operator', 'create', 'unknown_report_target', :target_id)",
        {"target_id": str(uuid4())},
    )
    assert (state, constraint) == ("23514", "audit_logs_target_type_check")


def test_direct_sql_refuses_wrong_pin_chains_and_non_human_publishers(upgraded):
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))
        other = Graph(graph.workspace_id, graph.run_id, graph.acquisition_id)
        other.principal_id = graph.principal_id
        _write_graph(connection, other, kind="markdown:v1", dedup_key=OTHER_DIGEST)
        published = _write_edition(connection, graph)

    with engine.begin() as connection:
        foreign_workspace = connection.execute(
            text("INSERT INTO workspaces (slug, name) VALUES ('foreign-report', 'Foreign') "
                 "RETURNING id")
        ).scalar_one()
    state, constraint = _refused_write(
        engine, lambda connection: _write_edition(
            connection, graph, board_workspace_id=foreign_workspace,
        ),
    )
    assert (state, constraint) == ("23503", "report_publications_board_fkey")

    # A pin naming another artifact's materialization has no satisfiable chain.
    state, constraint = _refused(
        engine,
        str(_INSERT_ITEM.text),
        {
            "publication_id": published.id,
            "ordinal": 1,
            "workspace_id": graph.workspace_id,
            "item_key": "borrowed",
            "artifact_id": graph.artifact_id,
            "version_id": graph.version_id,
            "materialization_id": other.materialization_id,
            "manifest_id": graph.manifest_id,
            "kind": "timeseries:v1",
            "digest": DIGEST,
        },
    )
    assert (state, constraint) == ("23503", "report_items_materialization_fkey")

    # A pin naming a version that is not the materialization's own definition.
    second_version = uuid4()
    with engine.begin() as connection:
        connection.execute(
            _INSERT_VERSION,
            {
                "id": second_version,
                "artifact_id": graph.artifact_id,
                "workspace_id": graph.workspace_id,
                "kind": "timeseries:v1",
                "version_number": 2,
                "title": "Second definition",
                "spec": '{"schema_version": 1}',
                "definition_hash": OTHER_DIGEST,
                "principal_id": graph.principal_id,
            },
        )
    state, constraint = _refused(
        engine,
        str(_INSERT_ITEM.text),
        {
            "publication_id": published.id,
            "ordinal": 1,
            "workspace_id": graph.workspace_id,
            "item_key": "moved",
            "artifact_id": graph.artifact_id,
            "version_id": second_version,
            "materialization_id": graph.materialization_id,
            "manifest_id": graph.manifest_id,
            "kind": "timeseries:v1",
            "digest": DIGEST,
        },
    )
    assert (state, constraint) == ("23503", "report_items_materialization_fkey")

    # A citation must name exactly the materialization the cited item pinned.
    with engine.begin() as connection:
        connection.execute(
            _INSERT_ITEM,
            {
                "publication_id": published.id,
                "ordinal": 1,
                "workspace_id": graph.workspace_id,
                "item_key": "narrative",
                "artifact_id": other.artifact_id,
                "version_id": other.version_id,
                "materialization_id": other.materialization_id,
                "manifest_id": other.manifest_id,
                "kind": "markdown:v1",
                "digest": DIGEST,
            },
        )
    newer_materialization = uuid4()
    with engine.begin() as connection:
        connection.execute(
            _INSERT_MATERIALIZATION,
            {
                "id": newer_materialization,
                "artifact_id": graph.artifact_id,
                "version_id": graph.version_id,
                "workspace_id": graph.workspace_id,
                "input_manifest_id": graph.manifest_id,
                "payload": '{"schema_version": 1, "series": []}',
                "bytes": 34,
                "payload_hash": OTHER_DIGEST,
                "presentation_hash": DIGEST,
                "input_vector_hash": DIGEST,
                "dedup_key": OTHER_DIGEST,
            },
        )
    state, constraint = _refused(
        engine,
        str(_INSERT_CITATION.text),
        {
            "publication_id": published.id,
            "narrative_key": "narrative",
            "workspace_id": graph.workspace_id,
            "evidence_key": "chart",
            "artifact_id": graph.artifact_id,
            "version_id": graph.version_id,
            "materialization_id": newer_materialization,
            "digest": DIGEST,
        },
    )
    assert (state, constraint) == ("23503", "report_citations_evidence_fkey")
    with engine.begin() as connection:
        connection.execute(
            _INSERT_CITATION,
            {
                "publication_id": published.id,
                "narrative_key": "narrative",
                "workspace_id": graph.workspace_id,
                "evidence_key": "chart",
                "artifact_id": graph.artifact_id,
                "version_id": graph.version_id,
                "materialization_id": graph.materialization_id,
                "digest": DIGEST,
            },
        )

    # Only a human publishes: a service API key and an unacknowledged review are refused.
    state, constraint = _refused_write(
        engine,
        lambda connection: _write_edition(
            connection,
            graph,
            edition=2,
            principal_type="service",
            credential_kind="api_key",
            fingerprint=DIGEST,
        ),
    )
    assert (state, constraint) == ("23514", "chk_report_publications_publisher")
    state, constraint = _refused_write(
        engine,
        lambda connection: _write_edition(connection, graph, edition=2, acknowledged_pins=False),
    )
    assert (state, constraint) == ("23514", "chk_report_publications_acknowledged")

    # Pinned evidence cannot be removed from under an edition.
    state, constraint = _refused(
        engine,
        "DELETE FROM artifact_materializations WHERE id = :id",
        {"id": graph.materialization_id},
    )
    assert state in {"23503", "23514"}


def test_direct_sql_cannot_alter_remove_or_truncate_an_edition(upgraded):
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))
        published = _write_edition(connection, graph)

    for statement in (
        "UPDATE report_publications SET title = 'Renamed' WHERE id = :id",
        "UPDATE report_publications SET manifest = '{}'::jsonb WHERE id = :id",
        "DELETE FROM report_publications WHERE id = :id",
        "UPDATE report_publication_items SET payload_hash = :other WHERE publication_id = :id",
        "DELETE FROM report_publication_items WHERE publication_id = :id",
        "TRUNCATE report_publications, report_publication_items, report_publication_citations",
        "TRUNCATE report_publication_items CASCADE",
        "TRUNCATE report_publications CASCADE",
    ):
        state, _ = _refused(engine, statement, {"id": published.id, "other": OTHER_DIGEST})
        assert state == "23514", statement
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT manifest_hash FROM report_publications WHERE id = :id"),
            {"id": published.id},
        ).scalar_one() == DIGEST
        assert connection.execute(
            text("SELECT count(*) FROM report_publication_items WHERE publication_id = :id"),
            {"id": published.id},
        ).scalar_one() == 1
