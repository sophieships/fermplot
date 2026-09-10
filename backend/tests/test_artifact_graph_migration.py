"""Populated artifact-graph upgrade and the parent chains only the database can refuse."""

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.db.test_database import reset_test_database
from tests.test_schema_baseline import _alembic

pytestmark = pytest.mark.integration

PREVIOUS_REVISION = "job_failure_detail_20260906_01"
DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64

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


def _refused(engine, statement, parameters=None):
    """Run one statement in its own transaction and return the SQLSTATE it was refused with."""
    with pytest.raises(IntegrityError) as error:
        with engine.begin() as connection:
            connection.execute(text(statement), parameters or {})
    return error.value.orig.sqlstate, error.value.orig.diag.constraint_name


@pytest.fixture
def upgraded(guarded_database):
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_artifact"
    )
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


def test_artifact_upgrade_preserves_prior_rows_and_admits_its_audit_targets(upgraded):
    target, engine = upgraded
    previous = _alembic(target, "upgrade", PREVIOUS_REVISION)
    assert previous.returncode == 0, previous.stderr
    with engine.begin() as connection:
        graph = _seed_domain(connection)
        connection.execute(
            text(
                "INSERT INTO audit_logs (actor, action, target_type, target_id)"
                " VALUES ('Synthetic operator', 'create', 'response_job', :target_id)"
            ),
            {"target_id": str(uuid4())},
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
            text("SELECT count(*) FROM runs WHERE id = :run_id"), {"run_id": graph.run_id}
        ).scalar_one() == 1
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO audit_logs (actor, action, target_type, target_id)"
                " VALUES ('Synthetic operator', 'create', 'artifact', :target_id)"
            ),
            {"target_id": str(uuid4())},
        )
    state, constraint = _refused(
        engine,
        "INSERT INTO audit_logs (actor, action, target_type, target_id)"
        " VALUES ('Synthetic operator', 'create', 'artifact_board', :target_id)",
        {"target_id": str(uuid4())},
    )
    assert (state, constraint) == ("23514", "audit_logs_target_type_check")


def test_direct_sql_refuses_wrong_artifact_parent_chains(upgraded):
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))

    foreign = Graph(graph.workspace_id, graph.run_id, graph.acquisition_id)
    state, constraint = _refused(
        engine,
        """
        INSERT INTO artifacts (
            id, workspace_id, kind, title, version_count, head_version_id,
            principal_id, principal_type, actor_name, credential_kind
        ) VALUES (
            :id, :workspace_id, 'timeseries:v1', 'Borrowed head', 1, :head_version_id,
            :principal_id, 'user', 'Synthetic author', 'development'
        )
        """,
        {
            "id": foreign.artifact_id,
            "workspace_id": graph.workspace_id,
            "head_version_id": graph.version_id,
            "principal_id": foreign.principal_id,
        },
    )
    assert (state, constraint) == ("23503", "artifacts_head_version_fkey")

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
        "UPDATE artifacts SET head_version_id = :version_id, version_count = 2,"
        " record_revision = record_revision + 1 WHERE id = :artifact_id",
        {"version_id": second_version, "artifact_id": graph.artifact_id},
    )
    assert (state, constraint) == ("23503", "artifacts_head_materialization_fkey")

    state, constraint = _refused(
        engine,
        """
        INSERT INTO artifact_versions (
            artifact_id, workspace_id, kind, version_number, title,
            spec_schema_version, spec, definition_hash,
            principal_id, principal_type, actor_name, credential_kind
        ) VALUES (
            :artifact_id, :workspace_id, 'kpi:v1', 3, 'Wrong kind',
            1, '{"schema_version": 1}', :definition_hash,
            :principal_id, 'user', 'Synthetic author', 'development'
        )
        """,
        {
            "artifact_id": graph.artifact_id,
            "workspace_id": graph.workspace_id,
            "definition_hash": OTHER_DIGEST,
            "principal_id": graph.principal_id,
        },
    )
    assert (state, constraint) == ("23503", "artifact_versions_artifact_fkey")

    other_run = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO runs (id, workspace_id, name)"
                " VALUES (:id, :workspace_id, 'Unrelated run')"
            ),
            {"id": other_run, "workspace_id": graph.workspace_id},
        )
    state, constraint = _refused(
        engine,
        "INSERT INTO artifact_dependencies"
        " (manifest_id, ordinal, workspace_id, edge_kind, run_id, acquisition_id)"
        " VALUES (:manifest_id, 2, :workspace_id, 'acquisition', :run_id, :acquisition_id)",
        {
            "manifest_id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "run_id": other_run,
            "acquisition_id": graph.acquisition_id,
        },
    )
    assert (state, constraint) == ("23503", "artifact_dependencies_acquisition_fkey")

    state, _ = _refused(
        engine,
        "INSERT INTO artifact_dependencies"
        " (manifest_id, ordinal, workspace_id, edge_kind, run_id)"
        " VALUES (:manifest_id, 3, :workspace_id, 'run', :run_id)",
        {
            "manifest_id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "run_id": other_run,
        },
    )
    assert state == "23514"


def test_direct_sql_refuses_mutating_or_deleting_frozen_evidence(upgraded):
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))

    for statement, parameters in (
        (
            "UPDATE artifact_versions SET title = 'Renamed' WHERE id = :id",
            {"id": graph.version_id},
        ),
        ("DELETE FROM artifact_versions WHERE id = :id", {"id": graph.version_id}),
        (
            "UPDATE artifact_materializations SET payload = '{}'::jsonb WHERE id = :id",
            {"id": graph.materialization_id},
        ),
        (
            "DELETE FROM artifact_materializations WHERE id = :id",
            {"id": graph.materialization_id},
        ),
        (
            "UPDATE artifact_dependencies SET data_revision = 9 WHERE manifest_id = :id",
            {"id": graph.manifest_id},
        ),
        ("DELETE FROM artifact_input_manifests WHERE id = :id", {"id": graph.manifest_id}),
        (
            "UPDATE artifacts SET title = 'Renamed' WHERE id = :id",
            {"id": graph.artifact_id},
        ),
    ):
        state, _ = _refused(engine, statement, parameters)
        assert state == "23514", statement

    childless = uuid4()
    with engine.begin() as connection:
        connection.execute(
            _INSERT_ARTIFACT,
            {
                "id": childless,
                "workspace_id": graph.workspace_id,
                "kind": "markdown:v1",
                "title": "Never materialized",
                "version_count": 0,
                "head_version_id": None,
                "head_materialization_id": None,
                "principal_id": graph.principal_id,
            },
        )
    state, _ = _refused(
        engine, "DELETE FROM artifacts WHERE id = :id", {"id": childless}
    )
    assert state == "23514"

    for statement, parameters, constraint in (
        (
            "DELETE FROM acquisitions WHERE id = :id",
            {"id": graph.acquisition_id},
            "artifact_dependencies_acquisition_fkey",
        ),
        (
            "DELETE FROM runs WHERE id = :id",
            {"id": graph.run_id},
            "artifact_dependencies_run_fkey",
        ),
    ):
        state, refused_by = _refused(engine, statement, parameters)
        assert (state, refused_by) == ("23503", constraint), statement

    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE artifacts SET state = 'archived', archived_at = now(),"
                " record_revision = record_revision + 1 WHERE id = :id"
            ),
            {"id": graph.artifact_id},
        )
    state, _ = _refused(
        engine,
        "UPDATE artifacts SET title = 'After archive',"
        " record_revision = record_revision + 1 WHERE id = :id",
        {"id": graph.artifact_id},
    )
    assert state == "23514"
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT payload_hash FROM artifact_materializations WHERE id = :id"),
            {"id": graph.materialization_id},
        ).scalar_one() == DIGEST


def test_direct_sql_refuses_truncating_the_immutable_artifact_tables(upgraded):
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))

    for table in (
        "artifact_versions",
        "artifact_input_manifests",
        "artifact_dependencies",
        "artifact_materializations",
    ):
        state, _ = _refused(engine, f"TRUNCATE TABLE {table} CASCADE")
        assert state == "23514", table

    with engine.begin() as connection:
        assert connection.execute(
            text("SELECT count(*) FROM artifact_materializations WHERE id = :id"),
            {"id": graph.materialization_id},
        ).scalar_one() == 1


def test_direct_sql_refuses_an_edge_a_published_manifest_never_declared(upgraded):
    """A manifest's edge set is exactly the count it published; it can never grow."""
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))

    other_run = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO runs (id, workspace_id, name)"
                " VALUES (:id, :workspace_id, 'Late run')"
            ),
            {"id": other_run, "workspace_id": graph.workspace_id},
        )
    state, _ = _refused(
        engine,
        "INSERT INTO artifact_dependencies"
        " (manifest_id, ordinal, workspace_id, edge_kind, run_id, data_revision)"
        " VALUES (:manifest_id, 2, :workspace_id, 'run', :run_id, 0)",
        {
            "manifest_id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "run_id": other_run,
        },
    )
    assert state == "23514"
    state, _ = _refused(
        engine,
        "INSERT INTO artifact_dependencies"
        " (manifest_id, ordinal, workspace_id, edge_kind, run_id, data_revision)"
        " VALUES (:manifest_id, 0, :workspace_id, 'run', :run_id, 0)",
        {
            "manifest_id": graph.manifest_id,
            "workspace_id": graph.workspace_id,
            "run_id": other_run,
        },
    )
    assert state == "23505"
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT count(*) FROM artifact_dependencies WHERE manifest_id = :id"),
            {"id": graph.manifest_id},
        ).scalar_one() == 2


def test_direct_sql_refuses_an_edge_carrying_an_identity_its_kind_never_pins(upgraded):
    """A run edge cannot smuggle a response identity past its composite foreign keys."""
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))

    for column, value in (
        ("response_id", str(uuid4())),
        ("spec_version_id", str(uuid4())),
        ("analysis_result_id", str(uuid4())),
        ("scientific_input_manifest_id", str(uuid4())),
        ("source_sha256", OTHER_DIGEST),
        ("digest", OTHER_DIGEST),
    ):
        state, constraint = _refused(
            engine,
            "INSERT INTO artifact_dependencies"
            f" (manifest_id, ordinal, workspace_id, edge_kind, run_id, data_revision, {column})"
            " VALUES (:manifest_id, 1, :workspace_id, 'run', :run_id, 0, :value)",
            {
                "manifest_id": graph.manifest_id,
                "workspace_id": graph.workspace_id,
                "run_id": graph.run_id,
                "value": value,
            },
        )
        assert (state, constraint) == ("23514", "chk_artifact_dep_shape"), column


def test_direct_sql_refuses_changing_an_upload_a_saved_artifact_pinned(upgraded):
    """A chart's pinned source keeps the exact upload and checksum it was captured from."""
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    with engine.begin() as connection:
        graph = _write_graph(connection, _seed_domain(connection))
        upload_id = connection.execute(
            text(
                "INSERT INTO uploaded_files"
                " (workspace_id, filename, file_path, file_size, status)"
                " VALUES (:workspace_id, 'pinned.csv', 'runs/pinned.csv', 12, 'completed')"
                " RETURNING id"
            ),
            {"workspace_id": graph.workspace_id},
        ).scalar_one()
        source_id = connection.execute(
            text(
                "INSERT INTO data_sources"
                " (workspace_id, run_id, uploaded_file_id, source_type, checksum)"
                " VALUES (:workspace_id, :run_id, :upload_id, 'upload', :checksum)"
                " RETURNING id"
            ),
            {
                "workspace_id": graph.workspace_id,
                "run_id": graph.run_id,
                "upload_id": upload_id,
                "checksum": DIGEST,
            },
        ).scalar_one()

    pinned = Graph(graph.workspace_id, graph.run_id, graph.acquisition_id)
    with engine.begin() as connection:
        connection.execute(
            _INSERT_MANIFEST,
            {
                "id": pinned.manifest_id,
                "workspace_id": graph.workspace_id,
                "manifest_kind": "series_selection:v1",
                "root_sha256": OTHER_DIGEST,
                "selection": '{"schema_version": 1}',
                "edge_count": 1,
            },
        )
        connection.execute(
            text(
                "INSERT INTO artifact_dependencies"
                " (manifest_id, ordinal, workspace_id, edge_kind, data_source_id, source_sha256)"
                " VALUES (:manifest_id, 0, :workspace_id, 'data_source', :source_id, :checksum)"
            ),
            {
                "manifest_id": pinned.manifest_id,
                "workspace_id": graph.workspace_id,
                "source_id": source_id,
                "checksum": DIGEST,
            },
        )

    for statement, parameters in (
        (
            "UPDATE data_sources SET checksum = :checksum WHERE id = :id",
            {"checksum": OTHER_DIGEST, "id": source_id},
        ),
        (
            "UPDATE data_sources SET uploaded_file_id = NULL WHERE id = :id",
            {"id": source_id},
        ),
        ("DELETE FROM uploaded_files WHERE id = :id", {"id": upload_id}),
        (
            "UPDATE uploaded_files SET file_path = 'runs/moved.csv' WHERE id = :id",
            {"id": upload_id},
        ),
    ):
        state, _ = _refused(engine, statement, parameters)
        assert state == "23514", statement

    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT checksum FROM data_sources WHERE id = :id"), {"id": source_id}
        ).scalar_one() == DIGEST


def test_downgrading_a_populated_artifact_graph_is_refused_upfront(upgraded):
    """Nothing is dropped while a saved artifact or its audit history is still retained."""
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr

    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO audit_logs (actor, action, target_type, target_id)"
                " VALUES ('Synthetic operator', 'create', 'artifact', :target_id)"
            ),
            {"target_id": str(uuid4())},
        )
    audited = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert audited.returncode != 0
    assert "restore a verified backup" in audited.stderr, audited.stderr
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT to_regclass('public.artifacts')")
        ).scalar_one() is not None

    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM audit_logs WHERE target_type IN ('artifact', 'artifact_request')")
        )
        graph = _write_graph(connection, _seed_domain(connection))
    populated = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert populated.returncode != 0
    assert "restore a verified backup" in populated.stderr, populated.stderr
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT count(*) FROM artifact_materializations WHERE id = :id"),
            {"id": graph.materialization_id},
        ).scalar_one() == 1


def test_downgrading_an_unused_artifact_graph_removes_every_object(upgraded):
    target, engine = upgraded
    head = _alembic(target, "upgrade", "head")
    assert head.returncode == 0, head.stderr
    cleared = _alembic(target, "downgrade", PREVIOUS_REVISION)
    assert cleared.returncode == 0, cleared.stderr
    with engine.connect() as connection:
        for table in ("artifacts", "artifact_versions", "artifact_dependencies"):
            assert connection.execute(
                text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}
            ).scalar_one() is None
        assert connection.execute(
            text(
                "SELECT count(*) FROM pg_trigger"
                " WHERE tgname IN ('trg_artifact_pinned_source_guard',"
                " 'trg_artifact_pinned_upload_guard')"
            )
        ).scalar_one() == 0
    restored = _alembic(target, "upgrade", "head")
    assert restored.returncode == 0, restored.stderr
