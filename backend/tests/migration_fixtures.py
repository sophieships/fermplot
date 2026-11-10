"""Shared migration commands, database URLs and artifact graph constraint fixtures."""

import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.db.test_database import reset_test_database

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def alembic_config(database_url: str) -> Config:
    """Return the backend's Alembic configuration bound to ``database_url``."""
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def _alembic(target, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run Alembic in a subprocess: env.py reads the *_DATABASE_URL variables before the config."""
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=BACKEND_ROOT,
        env=target.child_environment(),
        capture_output=True,
        text=True,
        check=False,
    )


def write_below_head(target, engine, revision: str, statement: str, parameters: dict) -> None:
    """Downgrade to `revision`, commit `statement` there, and upgrade back to head."""
    downgraded = _alembic(target, "downgrade", revision)
    assert downgraded.returncode == 0, downgraded.stderr
    with engine.begin() as connection:
        connection.execute(text(statement), parameters)
    upgraded = _alembic(target, "upgrade", "head")
    assert upgraded.returncode == 0, upgraded.stderr


def _psycopg_url(database_url: str, **changes: str) -> str:
    """Render a SQLAlchemy URL as a libpq URL, with `changes` applied to its parts."""
    return (
        make_url(database_url)
        .set(drivername="postgresql", **changes)
        .render_as_string(hide_password=False)
    )


def prepared_target(guarded_database, suffix: str, revision: str):
    """Reset a sibling database named by `suffix` and upgrade it to `revision`."""
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_{suffix}"
    )
    reset_test_database(target)
    previous = _alembic(target, "upgrade", revision)
    assert previous.returncode == 0, previous.stderr
    return target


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


def _audit_rows(engine):
    """Read the retained audit rows: identity, time, actor and target."""
    with engine.connect() as connection:
        return connection.execute(
            text("SELECT id, event_time, actor, target_type, target_id FROM audit_logs ORDER BY id")
        ).all()


@pytest.fixture
def migration_database(guarded_database):
    """Provide an empty sibling for tests that exercise historical revisions."""
    target = guarded_database.for_sibling_database(
        f"{guarded_database.target.database}_migration"
    )
    reset_test_database(target)
    engine = create_engine(target.migration_database_url)
    try:
        yield target, engine
    finally:
        engine.dispose()


@pytest.fixture
def migrated_engine(guarded_database):
    """Open an owner engine on the integration fixture's existing per-test head clone."""
    engine = create_engine(guarded_database.migration_database_url)
    try:
        yield engine
    finally:
        engine.dispose()
