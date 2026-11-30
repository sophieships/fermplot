"""Artifact and board graph rows written with direct SQL, for schema and migration tests."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import DIGEST, OTHER_DIGEST


_NATIVE_ORIGIN = '{"schema_version": 1, "kind": "absolute_utc"}'


_INSERT_ARTIFACT = text(
    """
    INSERT INTO artifacts (
        id, workspace_id, kind, title, version_count, head_version_id,
        head_materialization_id, principal_id, principal_type, actor_name, credential_kind
    ) VALUES (
        :id, :workspace_id, :kind, :title, :version_count, :head_version_id,
        :head_materialization_id, :principal_id, 'user', 'Synthetic author', 'development'
    )
    """
)


_INSERT_VERSION = text(
    """
    INSERT INTO artifact_versions (
        id, artifact_id, workspace_id, kind, version_number, title,
        spec_schema_version, spec, definition_hash,
        principal_id, principal_type, actor_name, credential_kind
    ) VALUES (
        :id, :artifact_id, :workspace_id, :kind, :version_number, :title,
        1, :spec, :definition_hash,
        :principal_id, 'user', 'Synthetic author', 'development'
    )
    """
)


_INSERT_MANIFEST = text(
    """
    INSERT INTO artifact_input_manifests (
        id, workspace_id, manifest_kind, schema_version, root_sha256, selection, edge_count
    ) VALUES (:id, :workspace_id, :manifest_kind, 1, :root_sha256, :selection, :edge_count)
    """
)


_INSERT_MATERIALIZATION = text(
    """
    INSERT INTO artifact_materializations (
        id, artifact_id, version_id, workspace_id, input_manifest_id, payload, payload_bytes,
        payload_hash, presentation_hash, input_vector_hash, dedup_key,
        renderer_profile, renderer_build, captured_at
    ) VALUES (
        :id, :artifact_id, :version_id, :workspace_id, :input_manifest_id, :payload, :bytes,
        :payload_hash, :presentation_hash, :input_vector_hash, :dedup_key,
        'interactive-v1', 'artifact-payload-1', now()
    )
    """
)


class Graph:
    """Identities of one artifact, its first version and that version's evidence."""

    def __init__(self, workspace_id, run_id, acquisition_id):
        self.workspace_id = workspace_id
        self.run_id = run_id
        self.acquisition_id = acquisition_id
        self.principal_id = uuid4()
        self.artifact_id = uuid4()
        self.version_id = uuid4()
        self.manifest_id = uuid4()
        self.materialization_id = uuid4()


def _seed_domain(connection):
    workspace_id = connection.execute(
        text("SELECT id FROM workspaces ORDER BY slug LIMIT 1")
    ).scalar_one()
    run_id = connection.execute(
        text(
            "INSERT INTO runs (workspace_id, name) VALUES (:workspace_id, 'Artifact run')"
            " RETURNING id"
        ),
        {"workspace_id": workspace_id},
    ).scalar_one()
    acquisition_id = connection.execute(
        text(
            "INSERT INTO acquisitions"
            " (workspace_id, run_id, source_kind, native_origin, identity_status)"
            f" VALUES (:workspace_id, :run_id, 'timeseries', '{_NATIVE_ORIGIN}'::jsonb,"
            " 'recorded') RETURNING id"
        ),
        {"workspace_id": workspace_id, "run_id": run_id},
    ).scalar_one()
    return Graph(workspace_id, run_id, acquisition_id)


def _write_graph(connection, graph, *, kind="timeseries:v1", dedup_key=DIGEST):
    """Create artifact, version, manifest and materialization in one deferred transaction."""
    connection.execute(
        _INSERT_ARTIFACT,
        {
            "id": graph.artifact_id,
            "workspace_id": graph.workspace_id,
            "kind": kind,
            "title": "Synthetic artifact",
            "version_count": 1,
            "head_version_id": graph.version_id,
            "head_materialization_id": graph.materialization_id,
            "principal_id": graph.principal_id,
        },
    )
    connection.execute(
        _INSERT_VERSION,
        {
            "id": graph.version_id,
            "artifact_id": graph.artifact_id,
            "workspace_id": graph.workspace_id,
            "kind": kind,
            "version_number": 1,
            "title": "Synthetic artifact",
            "spec": '{"schema_version": 1}',
            "definition_hash": DIGEST,
            "principal_id": graph.principal_id,
        },
    )
    connection.execute(
        _INSERT_MANIFEST,
        {
            "id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "manifest_kind": "series_selection:v1",
            "root_sha256": DIGEST,
            "selection": '{"schema_version": 1}',
            "edge_count": 2,
        },
    )
    connection.execute(
        text(
            "INSERT INTO artifact_dependencies"
            " (manifest_id, ordinal, workspace_id, edge_kind, run_id, data_revision)"
            " VALUES (:manifest_id, 0, :workspace_id, 'run', :run_id, 0)"
        ),
        {
            "manifest_id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "run_id": graph.run_id,
        },
    )
    connection.execute(
        text(
            "INSERT INTO artifact_dependencies"
            " (manifest_id, ordinal, workspace_id, edge_kind, run_id, acquisition_id)"
            " VALUES (:manifest_id, 1, :workspace_id, 'acquisition', :run_id, :acquisition_id)"
        ),
        {
            "manifest_id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "run_id": graph.run_id,
            "acquisition_id": graph.acquisition_id,
        },
    )
    connection.execute(
        _INSERT_MATERIALIZATION,
        {
            "id": graph.materialization_id,
            "artifact_id": graph.artifact_id,
            "version_id": graph.version_id,
            "workspace_id": graph.workspace_id,
            "input_manifest_id": graph.manifest_id,
            "payload": '{"schema_version": 1, "series": []}',
            "bytes": 34,
            "payload_hash": DIGEST,
            "presentation_hash": DIGEST,
            "input_vector_hash": DIGEST,
            "dedup_key": dedup_key,
        },
    )
    return graph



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
def populated(migrated_engine):
    """A board carrying one pinned chart and one narrative that cites it."""
    engine = migrated_engine
    with engine.begin() as connection:
        domain = _seed_domain(connection)
        chart = _write_graph(connection, domain)
        narrative = Graph(domain.workspace_id, domain.run_id, domain.acquisition_id)
        narrative.principal_id = chart.principal_id
        _write_graph(connection, narrative, kind="markdown:v1", dedup_key=OTHER_DIGEST)
        placement = _place(connection, Placement(chart, narrative))
    return engine, placement

