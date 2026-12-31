"""Isolated studies with source series and optional retained response scalars."""

import hashlib
from datetime import datetime, timedelta, timezone
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.rate_limit import limiter
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.models.domain import (
    Artifact,
    ArtifactDependency,
    ArtifactMaterialization,
    ArtifactVersion,
    Board,
    BoardCitation,
    BoardItem,
    DataSource,
    Job,
    MeasurementType,
    RetainedStorageCapacity,
    Run,
    ScientificPreparationAdmission,
    ScientificStorageBudget,
    Unit,
    UploadedFile,
)
from app.services import artifact_templates as templates
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers import job_queue
from app.workers.artifact_control import ARTIFACT_KIND
from app.workers.artifact_control import run_attempt as run_materialization
from app.workers.job_queue import JobRefused, transact
from tests.database_snapshots import StartingState, parameters, restored, starts_from
from tests.response_fixtures import (
    IN_PROCESS_WALL_SECONDS,
    _plan,
    _spec,
    claim_response,
    publish_claimed_response,
)
from tests.scientific_read_fixtures import FixtureReading, establish_scientific_read_fixture

ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc)
RUN_VALUES = ((1.0, 3.0, 5.0), (2.0, 6.0, 10.0))


class Study:
    """A bound two-run study and its scientific catalogue."""

    response_id: UUID
    spec_version_id: str

    def __init__(self, client, engine, actor, catalogue, experiment_id, run_ids, **authored):
        self.client = client
        self.engine = engine
        self.actor = actor
        self.catalogue = catalogue
        self.experiment_id = experiment_id
        self.run_ids = run_ids
        vars(self).update(authored)

    def etag(self, artifact_id: UUID) -> str:
        """Return the current artifact ETag the next command must present."""
        return self.client.get(f"/api/artifacts/{artifact_id}").headers["ETag"]


def _experiment_etag(client, experiment_id):
    return client.get(f"/api/experiments/{experiment_id}").headers["ETag"]


def _put(client, experiment_id, path, body):
    return client.put(
        f"/api/experiments/{experiment_id}/{path}",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": _experiment_etag(client, experiment_id),
        },
        json=body,
    )


def build_study(client, engine, actor, catalogue, tmp_path, run_values=RUN_VALUES) -> Study:
    """Create one planned, bound run per value series (two by default), with verified sources.

    The first run is the control unit's and every later run a treatment unit's.
    """
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Artifact study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])

    labels = [("Control", "control"), ("Treatment", "treatment")] + [
        (f"Treatment {number}", "treatment") for number in range(3, len(run_values) + 1)
    ]
    units = _put(
        client,
        experiment_id,
        "design-units",
        {
            "units": [
                {"label": label, "sample_role": role, "position": position}
                for position, (label, role) in enumerate(labels[: len(run_values)], start=1)
            ]
        },
    )
    assert units.status_code == 200, units.text
    unit_rows = client.get(f"/api/experiments/{experiment_id}/design-units").json()["units"]

    run_ids = []
    readings = []
    with Session(engine) as db:
        metric = db.get_one(MeasurementType, catalogue["metric_id"])
        for index, values in enumerate(run_values):
            run = Run(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                name=f"Artifact run {index}",
                status="completed",
                origin_ts_utc=ORIGIN,
                origin_kind="declared",
            )
            db.add(run)
            db.flush()
            for offset, value in enumerate(values):
                readings.append(
                    FixtureReading(
                        workspace_id=run.workspace_id,
                        run_id=run.id,
                        measurement_type_id=metric.id,
                        measurement_type_version=metric.current_version,
                        unit_id=catalogue["unit_id"],
                        time_hours=float(offset),
                        ts_utc=ORIGIN + timedelta(hours=offset),
                        value_numeric=value,
                        quality="good",
                    )
                )
            run_ids.append(run.id)
        db.flush()
        establish_scientific_read_fixture(db, readings=readings)
        for run_id in run_ids:
            source = db.scalar(select(DataSource).where(DataSource.run_id == run_id))
            path = tmp_path / str(source.id) / "input.csv"
            path.parent.mkdir(parents=True)
            path.write_bytes(f"synthetic fixture source for {run_id}\n".encode())
            uploaded = UploadedFile(
                id=uuid4(),
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                filename="input.csv",
                file_path=f"{source.id}/input.csv",
                file_size=path.stat().st_size,
            )
            db.add(uploaded)
            db.flush()
            source.uploaded_file_id = uploaded.id
            source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        db.commit()

    bound = client.post(
        f"/api/experiments/{experiment_id}/runs",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": _experiment_etag(client, experiment_id),
        },
        json={
            "bindings": [
                {"run_id": str(run_id), "unit_id": unit_rows[index]["id"]}
                for index, run_id in enumerate(run_ids)
            ]
        },
    )
    assert bound.status_code == 200, bound.text

    return Study(client, engine, actor, catalogue, experiment_id, run_ids)


def run_all_attempts(engine, tmp_path) -> int:
    """Run every queued response job through the real evaluator until it publishes."""
    published = 0
    while (claimed := claim_response(engine)) is not None:
        publish_claimed_response(
            engine, claimed, database_url=_database_url(engine), storage_root=tmp_path
        )
        published += 1
    return published


def series_environment(monkeypatch) -> None:
    """Reset the limiter and turn on the development features every series study uses."""
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("FEATURE_ARTIFACTS_ENABLED", "true")


def series_actor(principal_factory):
    """Return the sandbox scientist who owns every series study."""
    return principal_factory(
        "scientist",
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        workspace_slug="development-sandbox",
        workspace_name="Sandbox",
    )


def seed_series_catalogue(engine) -> dict:
    """Seed the development data and the synthetic unit and metric a series study measures."""
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(
            id=uuid4(), symbol="g/L-report", name="synthetic g/L", unit_type="concentration"
        )
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(),
            code="synthetic_artifact_titer",
            name="Synthetic artifact titer",
            data_type="numeric",
            default_unit_id=unit.id,
            is_active=True,
            is_reviewed=True,
            current_version=1,
        )
        db.add(metric)
        db.commit()
        return dict(unit_id=unit.id, metric_id=metric.id)


def bench_study(bench, built) -> Study:
    """Return the study a build made earlier, on the database being prepared."""
    return Study(*_bench_access(bench), **built["study"])


def _bench_access(bench):
    series_environment(bench.patch)
    actor = series_actor(bench.request.getfixturevalue("principal_factory"))
    return bench.client(actor), bench.engine, actor


def _series_state(bench, _built):
    client, engine, actor = _bench_access(bench)
    study = build_study(client, engine, actor, seed_series_catalogue(engine), bench.root)
    return {
        "study": {
            "catalogue": study.catalogue,
            "experiment_id": study.experiment_id,
            "run_ids": study.run_ids,
        }
    }


def _artifact_state(bench, built):
    study = prepare_artifact_study(bench_study(bench, built), bench.root)
    authored = {"response_id": study.response_id, "spec_version_id": study.spec_version_id}
    return {"study": built["study"] | authored}


SERIES_STUDY = StartingState(("series study",), _series_state)
ARTIFACT_STUDY = StartingState(("artifact study",), _artifact_state, parent=SERIES_STUDY)


def starts_from_default_study(state):
    """Start from ``state`` unless the test gives ``series_study`` its own run values."""
    return starts_from(lambda request: None if "series_study" in parameters(request) else state)


@pytest.fixture
@starts_from_default_study(SERIES_STUDY)
def series_study(guarded_database, monkeypatch, tmp_path, api_client, principal_factory, request):
    series_environment(monkeypatch)
    engine = create_engine(guarded_database.database_url)
    actor = series_actor(principal_factory)
    client = api_client(principal=actor)
    snapshot = restored(request, SERIES_STUDY)
    try:
        if snapshot is not None:
            snapshot.copy_files(tmp_path)
            yield Study(client, engine, actor, **snapshot.built["study"])
        else:
            yield build_study(
                client,
                engine,
                actor,
                seed_series_catalogue(engine),
                tmp_path,
                run_values=getattr(request, "param", RUN_VALUES),
            )
    finally:
        engine.dispose()


@pytest.fixture
@starts_from_default_study(ARTIFACT_STUDY)
def artifact_study(series_study, tmp_path, request):
    if restored(request, ARTIFACT_STUDY) is not None:
        return series_study
    return prepare_artifact_study(series_study, tmp_path)


def prepare_artifact_study(series_study, tmp_path):
    """Author a primary mean response on the study and publish its scalars for both runs."""
    author_response(series_study, tmp_path)
    compute_responses(series_study, tmp_path, series_study.run_ids)
    return series_study


def author_response(series_study, tmp_path, **response_options):
    """Activate a plan and author a primary mean response, computing nothing."""
    client, engine = series_study.client, series_study.engine
    catalogue, experiment_id = series_study.catalogue, series_study.experiment_id
    with Session(engine) as db:
        digest = hashlib.sha256(b"Synthetic artifact test quota, not capacity approval").hexdigest()
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                retained_limit_bytes=64 * 1024**2,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest=digest,
            )
        )
        registration, report = register_pilot_plan(
            db,
            plan=_plan(db, catalogue, source_unit_ids=[catalogue["unit_id"]]),
            operator="test-operator",
            activate=True,
        )
        assert report["ready"], report["issues"]
        db.commit()

    authored = _put(
        client,
        experiment_id,
        "responses",
        {
            "responses": [
                {
                    "label": "Mean",
                    "position": 1,
                    "is_primary": True,
                    "objective": "maximize",
                    "spec": _spec(catalogue, "sample_mean:v1"),
                    **response_options,
                }
            ]
        },
    )
    assert authored.status_code == 200, authored.text
    listed = client.get(f"/api/experiments/{experiment_id}/responses").json()["responses"]
    series_study.response_id = UUID(listed[0]["id"])
    series_study.spec_version_id = listed[0]["active_spec"]["id"]
    return series_study


def compute_responses(study, tmp_path, run_ids):
    """Admit the authored response for the named runs and publish their scalars."""
    admitted = study.client.post(
        f"/api/experiments/{study.experiment_id}/responses/recompute",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": _experiment_etag(study.client, study.experiment_id),
        },
        json={
            "run_ids": [str(run_id) for run_id in run_ids],
            "spec_version_ids": [study.spec_version_id],
        },
    )
    assert admitted.status_code == 202, admitted.text
    run_all_attempts(study.engine, tmp_path)


def _timeseries_spec(study, **overrides):
    return {
        "kind": "timeseries:v1",
        "title": "Titer over time",
        "query": {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": [str(run_id) for run_id in study.run_ids],
            "metric_ids": [str(study.catalogue["metric_id"])],
            **overrides,
        },
    }


def _table_query(study, **overrides):
    return {
        "kind": "table",
        "experiment_id": str(study.experiment_id),
        "run_ids": [str(run_id) for run_id in study.run_ids],
        **overrides,
    }


def _table_spec(study, **overrides):
    return {"kind": "response_table:v1", "title": "Response table", "query": _table_query(study)}


def _kpi_spec(study, **overrides):
    return {
        "kind": "kpi:v1",
        "title": "Mean of the treatment block",
        "query": _table_query(study),
        "response_id": str(study.response_id),
        "statistic": "mean",
        **overrides,
    }


def _markdown_spec(materialization_id=None):
    citation = (
        [{"type": "citation", "materialization_id": str(materialization_id), "label": "Fig 1"}]
        if materialization_id
        else []
    )
    return {
        "kind": "markdown:v1",
        "title": "Interpretation",
        "blocks": [
            {"type": "heading", "level": 2, "content": [{"type": "text", "value": "Findings"}]},
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "value": "The treatment block ran higher."},
                    *citation,
                ],
            },
        ],
    }


def _create(study, spec, *, key=None):
    return study.client.post(
        "/api/artifacts",
        headers={"Idempotency-Key": key or str(uuid4())},
        json={"spec": spec},
    )


def _created_artifact(study, spec, *, key=None):
    created = _create(study, spec, key=key)
    if created.status_code == 202:
        return UUID(complete_materialization(study, created)["artifact_id"])
    assert created.status_code == 201, created.text
    return UUID(created.json()["result"]["id"])


def _detail(study, artifact_id):
    read = study.client.get(f"/api/artifacts/{artifact_id}")
    assert read.status_code == 200, read.text
    return read.json()


def _archive_artifact(study, artifact_id):
    archived = study.client.post(
        f"/api/artifacts/{artifact_id}/archive",
        headers={"Idempotency-Key": str(uuid4()), "If-Match": study.etag(artifact_id)},
    )
    assert archived.status_code == 200, archived.text


def _database_url(engine):
    return engine.url.render_as_string(hide_password=False)


def claim_materialization(engine, kind=ARTIFACT_KIND):
    """Claim the next queued materialization job, as the worker's loop would."""
    return transact(engine, lambda db: job_queue.claim(db, kind, owner="artifact-test"))


def materialize(claim, engine, stop=None) -> str | None:
    """Run one claimed materialization in this process; return the code it was refused with."""
    try:
        run_materialization(
            claim,
            database_url=_database_url(engine),
            stop=stop or Event(),
            wall_deadline_monotonic=monotonic() + IN_PROCESS_WALL_SECONDS,
        )
    except JobRefused as refused:
        return refused.code
    return None


def complete_materialization(study, receipt):
    """Run the request accepted by the API and return the published evidence reference."""
    assert receipt.status_code == 202, receipt.text
    request_id = UUID(receipt.json()["result"]["id"])
    claim = claim_materialization(study.engine)
    assert claim is not None and claim.job_id == request_id
    assert materialize(claim, study.engine) is None
    read = study.client.get(f"/api/artifact-materialization-requests/{request_id}")
    assert read.status_code == 200, read.text
    return read.json()


def release_materialization(engine, claim, code, *, backend_confirmed=True):
    """End a claim that did not publish, as the worker's loop would; return the job state."""
    return transact(
        engine,
        lambda db: job_queue.release(db, claim, code, backend_confirmed=backend_confirmed),
    )


def _async_refresh(study, artifact_id, *, key=None):
    return study.client.post(
        f"/api/artifacts/{artifact_id}/refresh",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": study.etag(artifact_id)},
    )


def _counts(engine):
    with Session(engine) as db:
        return tuple(
            db.query(model).count()
            for model in (
                Artifact,
                ArtifactVersion,
                ArtifactMaterialization,
                ArtifactDependency,
                Board,
                BoardItem,
                BoardCitation,
            )
        )


def _comparison_bindings(study, **overrides):
    return {
        "run_ids": [str(run_id) for run_id in study.run_ids],
        "metric_id": str(study.catalogue["metric_id"]),
        "title": "Titer review",
        "narrative": "The treatment block ran higher than the control.",
        **overrides,
    }


def _review_bindings(study, **overrides):
    return {
        "experiment_id": str(study.experiment_id),
        "run_ids": [str(run_id) for run_id in study.run_ids],
        "response_id": str(study.response_id),
        "title": "Response review",
        "narrative": "Every planned unit reported a mean.",
        **overrides,
    }


def _preview(study, key, bindings):
    return study.client.post(f"/api/templates/{key}/preview", json={"bindings": bindings})


def _instantiate(study, key, bindings, *, idempotency_key=None):
    return study.client.post(
        f"/api/templates/{key}/instantiate",
        headers={"Idempotency-Key": idempotency_key or str(uuid4())},
        json={"bindings": bindings},
    )


def _board(study, board_id):
    read = study.client.get(f"/api/boards/{board_id}")
    assert read.status_code == 200, read.text
    return read.json()


def _counted_preparation(monkeypatch):
    """Count how many items a template actually prepared."""
    prepared: list = []
    original = templates.prepare_artifact

    def count(*arguments, **keywords):
        prepared.append(arguments[2].title)
        return original(*arguments, **keywords)

    monkeypatch.setattr(templates, "prepare_artifact", count)
    return prepared


def _job(engine, request_id):
    with Session(engine) as db:
        return db.get(Job, request_id)


def cancel_request(study, request_id, *, key=None) -> None:
    """Cancel a materialization request at the revision its read exposes."""
    path = f"/api/artifact-materialization-requests/{request_id}"
    read = study.client.get(path)
    assert read.status_code == 200, read.text
    cancelled = study.client.post(
        f"{path}/cancel",
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": read.json()["etag"]},
    )
    assert cancelled.status_code == 200, cancelled.text


def _held(db):
    """Return the preparation admissions that claims of jobs hold."""
    return (
        db.query(ScientificPreparationAdmission)
        .filter(
            ScientificPreparationAdmission.job_id.is_not(None),
            ScientificPreparationAdmission.finished_at.is_(None),
        )
        .all()
    )
