"""One real study with retained scalars, shared by every artifact integration case."""

import hashlib
from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    DataSource,
    Measurement,
    MeasurementType,
    RetainedStorageCapacity,
    Run,
    ScientificStorageBudget,
    UploadedFile,
)
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers.response_child import run_attempt
from app.workers.process_identity import HostIdentity
from app.workers.response_control import claim_next_attempt
from tests.scientific_read_fixtures import establish_scientific_read_fixture
from tests.test_response_jobs_api import _plan, _spec

HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())
ORIGIN = datetime(2026, 1, 1, tzinfo=timezone.utc)
RUN_VALUES = ((1.0, 3.0, 5.0), (2.0, 6.0, 10.0))


class Study:
    """A bound, planned, executed study with everything the four kinds need."""

    def __init__(self, client, engine, actor, catalogue, experiment_id, run_ids, response_id):
        self.client = client
        self.engine = engine
        self.actor = actor
        self.catalogue = catalogue
        self.experiment_id = experiment_id
        self.run_ids = run_ids
        self.response_id = response_id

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


def build_study(client, engine, actor, catalogue, tmp_path) -> Study:
    """Create the study, plan two units, bind two executed runs and publish their scalars."""
    created = client.post(
        "/api/experiments",
        headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Artifact study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])

    units = _put(
        client,
        experiment_id,
        "design-units",
        {
            "units": [
                {"label": "Control", "sample_role": "control", "position": 1},
                {"label": "Treatment", "sample_role": "treatment", "position": 2},
            ]
        },
    )
    assert units.status_code == 200, units.text
    unit_rows = client.get(f"/api/experiments/{experiment_id}/design-units").json()["units"]

    run_ids = []
    with Session(engine) as db:
        metric = db.get(MeasurementType, catalogue["metric_id"])
        for index, values in enumerate(RUN_VALUES):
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
                db.add(
                    Measurement(
                        id=uuid4(),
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
        establish_scientific_read_fixture(db, run_ids=run_ids)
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

    with Session(engine) as db:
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
                }
            ]
        },
    )
    assert authored.status_code == 200, authored.text
    listed = client.get(f"/api/experiments/{experiment_id}/responses").json()["responses"]
    response_id = UUID(listed[0]["id"])
    spec_version_id = listed[0]["active_spec"]["id"]

    admitted = client.post(
        f"/api/experiments/{experiment_id}/responses/recompute",
        headers={
            "Idempotency-Key": str(uuid4()),
            "If-Match": _experiment_etag(client, experiment_id),
        },
        json={
            "run_ids": [str(run_id) for run_id in run_ids],
            "spec_version_ids": [spec_version_id],
        },
    )
    assert admitted.status_code == 202, admitted.text
    run_all_attempts(engine, tmp_path)
    return Study(client, engine, actor, catalogue, experiment_id, run_ids, response_id)


def run_all_attempts(engine, tmp_path) -> int:
    """Claim and execute every queued response job through the real evaluator."""
    published = 0
    while True:
        with Session(engine) as db:
            claimed = claim_next_attempt(
                db, host=HOST, supervisor_pid=4242, supervisor_start_ticks=1, lease_seconds=120
            )
        if claimed is None:
            return published
        outcome = run_attempt(
            claimed,
            database_url=str(engine.url.render_as_string(hide_password=False)),
            storage_root=tmp_path,
            max_retained_bytes=8 * 1024**2,
            stop=Event(),
        )
        assert outcome["outcome"] == "published", outcome
        published += 1
