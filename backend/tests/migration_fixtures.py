"""Shared migration commands, database URLs, constraint fixtures and pre-revision rows."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPER_USER_ID
from app.db.test_database import reset_test_database
from app.models.domain import (
    AnalysisResult, AnalysisRun, CurationAction, DataSource, Experiment, IngestionJob,
    Measurement, MeasurementRaw, MeasurementType, MetricMapping, Run, RunEvent,
    Sample, UploadedFile, Workspace,
)
from app.services import retained_input_files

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


def _insert(connection, statement: str, **parameters) -> None:
    connection.execute(text(statement), parameters)


def _seed_workspace_graph(engine: Engine) -> dict[str, UUID]:
    owners = ("workspace", "experiment", "run", "file", "source", "job", "mapping",
              "raw", "analysis", "result", "event", "measurement", "sample", "curation")
    ids = {f"{owner}_{suffix}": uuid4() for owner in owners for suffix in ("a", "b")}
    ids.update({f"{owner}_a2": uuid4() for owner in ("run", "source", "analysis", "result")})
    with Session(engine) as db:
        ids["measurement_type"] = db.scalar(select(MeasurementType.id).order_by(MeasurementType.code).limit(1))
        metric = ids["measurement_type"]
        for suffix in ("a", "b"):
            workspace, run, source = (ids[f"{owner}_{suffix}"] for owner in ("workspace", "run", "source"))
            db.add(Workspace(id=workspace, slug=f"workspace-{suffix}", name=f"Workspace {suffix.upper()}"))
            db.flush()
            db.add(Experiment(id=ids[f"experiment_{suffix}"], workspace_id=workspace, name=f"Experiment {suffix.upper()}"))
            db.add(UploadedFile(id=ids[f"file_{suffix}"], workspace_id=workspace, filename=f"{suffix}.csv", file_size=1))
            db.flush()
            db.add(Run(id=run, workspace_id=workspace, experiment_id=ids[f"experiment_{suffix}"], name=f"Run {suffix.upper()}"))
            db.flush()
            db.add(DataSource(id=source, workspace_id=workspace, run_id=run,
                              uploaded_file_id=ids[f"file_{suffix}"], source_type="csv_upload", source_name=f"source-{suffix}"))
            db.add(AnalysisRun(id=ids[f"analysis_{suffix}"], workspace_id=workspace, run_id=run,
                               analysis_type="growth", method_version="v1"))
            db.add(RunEvent(id=ids[f"event_{suffix}"], run_id=run, event_type="sample"))
            db.add(Measurement(id=ids[f"measurement_{suffix}"], workspace_id=workspace,
                               run_id=run, file_id=ids[f"file_{suffix}"], measurement_type_id=metric,
                               time_hours=0, value_numeric=1))
            db.add(CurationAction(id=ids[f"curation_{suffix}"], workspace_id=workspace,
                                  action_type="mark_invalid", actor="test"))
            db.flush()
            db.add(IngestionJob(id=ids[f"job_{suffix}"], data_source_id=source))
            db.add(MetricMapping(id=ids[f"mapping_{suffix}"], data_source_id=source,
                                 column_name=f"value-{suffix}", measurement_type_id=metric, resolution_method="exact"))
            db.add(AnalysisResult(id=ids[f"result_{suffix}"], analysis_run_id=ids[f"analysis_{suffix}"],
                                  result_type="scalar", measurement_type_id=metric))
            db.add(Sample(id=ids[f"sample_{suffix}"], run_id=run, data_source_id=source,
                          sample_code=f"sample-{suffix}", run_event_id=ids[f"event_{suffix}"]))
            db.flush()
            db.add(MeasurementRaw(id=ids[f"raw_{suffix}"], job_id=ids[f"job_{suffix}"],
                                  data_source_id=source, row_index=0, column_name=f"value-{suffix}",
                                  value_condition="blank"))
        db.add(Run(id=ids["run_a2"], workspace_id=ids["workspace_a"],
                   experiment_id=ids["experiment_a"], name="Run A2"))
        db.flush()
        db.add(DataSource(id=ids["source_a2"], workspace_id=ids["workspace_a"],
                          run_id=ids["run_a2"], source_type="api_import", source_name="source-a2"))
        db.add(AnalysisRun(id=ids["analysis_a2"], workspace_id=ids["workspace_a"],
                           run_id=ids["run_a2"], analysis_type="growth", method_version="v1"))
        db.flush()
        db.add(AnalysisResult(id=ids["result_a2"], analysis_run_id=ids["analysis_a2"],
                              result_type="scalar", measurement_type_id=metric))
        db.commit()
    return ids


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


@pytest.fixture
def version_1_chunks(monkeypatch):
    """Write chunks as format 1 records, as releases before compressed_chunks_20261119_01 did."""
    monkeypatch.setattr(retained_input_files, "encode_chunk", lambda records: (1, records))


_PINS = text(
    """
    SELECT v.workspace_id, v.experiment_id, v.response_id, v.method,
           p.id AS plan_id, p.plan_digest, p.catalogue_epoch
    FROM experiment_response_spec_versions AS v
    CROSS JOIN active_pilot_catalogue_plan AS a
    JOIN pilot_catalogue_registrations AS p ON p.id = a.registration_id
    WHERE v.id = :version
    """
)
_RECEIPT = text(
    """
    INSERT INTO command_receipts (
        id, workspace_id, principal_id, principal_type, operation, idempotency_key,
        request_hash, status_code, result_kind, result_id, result_record_revision,
        result_context_revision, experiment_id
    ) VALUES (
        :receipt, :workspace, :principal, 'user', 'experiment.responses.recompute', :key,
        :digest, 202, 'response_job_batch', :batch, 0, 0, :experiment
    )
    """
)
_RECEIPT_EXPERIMENT = text(
    """
    INSERT INTO command_receipt_experiments (
        receipt_id, experiment_id, workspace_id, record_revision, context_revision
    ) VALUES (:receipt, :experiment, :workspace, 0, 0)
    """
)
_BATCH = text(
    """
    INSERT INTO response_job_batches (
        id, workspace_id, experiment_id, receipt_id, run_ids, spec_version_ids, job_count,
        expected_record_revision, expected_context_revision, principal_id, actor_name
    ) VALUES (
        :batch, :workspace, :experiment, :receipt, :runs, :versions, 1, 0, 0, :principal,
        'Synthetic author'
    )
    """
)
_STORED_JOB = """
    INSERT INTO response_jobs (
        id, workspace_id, experiment_id, batch_id, run_id, response_id, spec_version_id,
        request_hash, resolver_implementation_digest, run_data_revision, catalogue_epoch,
        dependency_digest, admission_order, method, implementation_digest,
        plan_registration_id, plan_digest, principal_id, principal_type, actor_name,
        credential_kind, state, failure_code, failure_detail, attempt_count,
        analysis_run_id, analysis_result_id, control_revision, cancel_requested_at,
        finished_at
    ) VALUES (
        :job, :workspace, :experiment, :batch, :run, :response, :version,
        :digest, :digest, 0, :epoch, :dependency, :admission, :method, :digest,
        :plan, :plan_digest, :principal, 'user', 'Synthetic author', 'development',
        :state, :failure, :detail, :attempts, :execution, :result, :revision,
        {cancelled}, {finished}
    )
"""
def legacy_execution(connection, run_id) -> tuple[UUID, UUID]:
    """Insert a pre-scientific analysis run and its result on ``run_id``; return both ids."""
    execution_id = connection.execute(
        text(
            "INSERT INTO analysis_runs (workspace_id, run_id, analysis_type, method_version) "
            "SELECT workspace_id, id, 'growth_peak', 'legacy:v4' FROM runs WHERE id = :run_id "
            "RETURNING id"
        ),
        {"run_id": run_id},
    ).scalar_one()
    result_id = connection.execute(
        text(
            "INSERT INTO analysis_results (analysis_run_id, result_type) "
            "VALUES (:id, 'growth_rate') RETURNING id"
        ),
        {"id": execution_id},
    ).scalar_one()
    return execution_id, result_id


def stored_response_job(
    connection, *, version_id, run_id, admission_order, state="queued", attempts=0,
    revision=0, failure=None, detail=None, cancelled=False, result=None, dependency=None,
) -> UUID:
    """Insert one response job with its batch and receipt into the schema before revision 0096.

    The job pins the active plan; ``result`` holds its execution and result ids, and
    ``dependency`` its dependency digest, a fresh one when absent.
    """
    version_id, run_id = UUID(str(version_id)), UUID(str(run_id))
    pins = connection.execute(_PINS, {"version": version_id}).one()
    job_id, batch_id, receipt_id = uuid4(), uuid4(), uuid4()
    owner = {
        "workspace": pins.workspace_id,
        "experiment": pins.experiment_id,
        "principal": DEVELOPER_USER_ID,
        "batch": batch_id,
        "receipt": receipt_id,
    }
    connection.execute(_RECEIPT, {**owner, "key": str(uuid4()), "digest": DIGEST})
    connection.execute(_RECEIPT_EXPERIMENT, owner)
    connection.execute(_BATCH, {**owner, "runs": [run_id], "versions": [version_id]})
    execution, result_id = result or (None, None)
    connection.execute(
        text(
            _STORED_JOB.format(
                cancelled="now()" if cancelled else "NULL",
                finished="now()" if state in ("succeeded", "failed", "cancelled") else "NULL",
            )
        ),
        {
            **owner,
            "job": job_id,
            "run": run_id,
            "response": pins.response_id,
            "version": version_id,
            "digest": DIGEST,
            "epoch": pins.catalogue_epoch,
            "dependency": dependency or uuid4().hex * 2,
            "admission": admission_order,
            "method": pins.method,
            "plan": pins.plan_id,
            "plan_digest": pins.plan_digest,
            "state": state,
            "failure": failure,
            "detail": None if detail is None else json.dumps(detail),
            "attempts": attempts,
            "execution": execution,
            "result": result_id,
            "revision": revision,
        },
    )
    return job_id
