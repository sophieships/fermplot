"""Queued upload destinations publish binding and science atomically."""

import errno
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api import upload_commands, upload_files
from app.api.endpoints import upload
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID, membership_id
from app.models.domain import (
    AssayResult,
    CommandReceipt,
    CommandReceiptExperiment,
    DataSource,
    Experiment,
    ExperimentDesignUnit,
    ExperimentUnitBinding,
    IngestionJob,
    IngestionUploadDestination,
    Measurement,
    RetainedStorageCapacity,
    Role,
    Run,
    Sample,
    ScientificStorageReservation,
    ServicePrincipal,
    UploadedFile,
    UserSession,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from app.services import experiments
from app.services.curation_errors import CurationValidationError
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.retained_storage import reconcile_upload_reservations
from app.services.upload_destination import UploadDestinationError
from app.workers.ingestion import IngestionWorker
from tests.factories.users import lapse_family, revoke_family
from tests.planning_fixtures import (
    _counts,
    _create,
    _design_edit,
    _destination_fixture,
    _destination_upload,
)
from tests.planning_fixtures import (
    planning as planning,
)
from tests.upload_fixtures import PLAIN_CSV, _plain_upload, _row_counts, _upload_capacity

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("route", ["destination", "plain"])
@pytest.mark.parametrize("sync", ["file", "destination_dir", "root"])
def test_upload_sync_failure_removes_uncommitted_files(
    planning, monkeypatch, tmp_path, sync, route
):
    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    before = _row_counts(engine, (Run, DataSource))

    def fail_sync(target):
        if (sync == "root" and target == tmp_path) or (
            sync == "destination_dir" and target != tmp_path
        ):
            raise OSError(errno.EIO, "upload sync failed")

    def fail_file_sync(descriptor):
        if stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EIO, "upload sync failed")

    if sync == "file":
        monkeypatch.setattr(os, "fsync", fail_file_sync)
    else:
        monkeypatch.setattr(upload_files, "fsync_directory", fail_sync)
    if route == "destination":
        response = _destination_upload(client, experiment_id, unit_id)
    else:
        response = _plain_upload(client)
    assert response.status_code == 500, response.text
    with Session(engine) as db:
        for model in (IngestionJob, IngestionUploadDestination, UploadedFile):
            assert db.query(model).count() == 0
    assert _row_counts(engine, (Run, DataSource)) == before
    assert not list(tmp_path.rglob("*.csv*"))


def test_destination_upload_pins_when_worker_binds_the_run(planning, monkeypatch, tmp_path):
    client, engine, _ = planning
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    created = _create(client)
    assert created.status_code == 201, created.text
    experiment_id, unit_id = created.json()["result"]["id"], uuid4()
    analysis_plan_path = f"/api/experiments/{experiment_id}/analysis-plan"
    with Session(engine) as db, db.begin():
        db.add(
            ExperimentDesignUnit(
                id=unit_id,
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                experiment_id=UUID(experiment_id),
                position=1,
                sample_role="control",
            )
        )
    queued = _destination_upload(client, experiment_id, str(unit_id))
    assert queued.status_code == 202, queued.text
    assert client.get(analysis_plan_path).json()["current"] is None

    with Session(engine) as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None

    analysis_plan = client.get(analysis_plan_path).json()
    assert analysis_plan["total"] == 1
    assert analysis_plan["current"]["revision"] == 1
    assert analysis_plan["current"]["convention_version"] == 2
    assert analysis_plan["current"]["first_use_operation"] == "experiments.upload_destination"


@pytest.mark.parametrize("file_kind", ["timeseries", "assay"])
def test_destination_upload_publishes_binding_with_science(
    planning, monkeypatch, tmp_path, file_kind
):

    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    with Session(engine) as db:
        membership = db.get(
            WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        )
        membership.role_id = db.query(Role.id).filter_by(name="technician").scalar()
        db.commit()
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    content = (
        b"sample_code,sample_time_hours,analyte,value,unit\nS1,0,glucose,1,g/L\nS2,1,glucose,2,g/L\n"
        if file_kind == "assay"
        else None
    )
    queued = _destination_upload(
        client,
        experiment_id,
        unit_id,
        key="destination-upload",
        etag=etag,
        content=content,
        file_kind=file_kind,
    )
    assert queued.status_code == 202, queued.text
    assert queued.json()["expected_record_revision"] == "3"
    job_id = queued.json()["job_id"]
    before = _counts(engine)
    with Session(engine) as db:
        experiment = db.get(Experiment, experiment_id)
        intent = db.query(IngestionUploadDestination).filter_by(job_id=job_id).one()
        run_id = intent.run_id
        assert experiment.status == "planned" and experiment.record_revision == 3
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id is None
        assert db.get(Run, run_id).experiment_id is None
        assert db.query(ExperimentUnitBinding).count() == 0
        assert db.query(Measurement).count() == 0
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    with Session(engine) as db:
        experiment = db.get(Experiment, experiment_id)
        assert experiment.status == "active"
        assert (experiment.record_revision, experiment.context_revision) == (4, 4)
        assert db.get(Run, run_id).experiment_id == experiment.id
        assert db.get(Run, run_id).data_revision == 1
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id == run_id
        assert db.query(ExperimentUnitBinding).count() == 1
        if file_kind == "timeseries":
            assert db.query(Measurement).filter_by(run_id=run_id).count() == 2
        else:
            assert db.query(AssayResult).join(Sample).filter(Sample.run_id == run_id).count() == 2
        assert db.get(IngestionJob, job_id).status == "completed"
        assert db.query(DataSource).filter_by(run_id=run_id).count() == 1
    detail = client.get(f"/api/ingestions/{job_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["result"]["destination"]["record_revision"] == "4"
    assert "api_key_fingerprint" not in detail.text and "destination_intent_id" not in detail.text
    replay = _destination_upload(
        client,
        experiment_id,
        unit_id,
        key="destination-upload",
        etag=etag,
        content=content,
        file_kind=file_kind,
    )
    assert replay.status_code == 202 and replay.json() == queued.json(), replay.text
    assert replay.headers["Command-Replayed"] == "true"
    assert _counts(engine)[2] == before[2]
    mismatch = _destination_upload(
        client,
        experiment_id,
        unit_id,
        key="destination-upload",
        etag=etag,
        content=b"Time (h),OD 600\n0,0.3\n",
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "idempotency_key_mismatch"
    assert len(list(tmp_path.rglob("*.csv"))) == 1
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize(
    "failure,exception_type",
    [
        ("stale", UploadDestinationError),
        ("retired", UploadDestinationError),
        ("revoked", UploadDestinationError),
        ("demoted", UploadDestinationError),
        ("archived", UploadDestinationError),
        ("capacity", UploadDestinationError),
        ("flag", UploadDestinationError),
        ("flag_at_commit", UploadDestinationError),
        ("empty", CurationValidationError),
        ("audit", RuntimeError),
        ("lease", RuntimeError),
    ],
)
def test_destination_upload_failures_leave_no_binding(
    planning, monkeypatch, tmp_path, failure, exception_type
):

    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    content = b"Time (h),Unrecognized metric\n0,0.1\n" if failure == "empty" else None
    queued = _destination_upload(client, experiment_id, unit_id, content=content)
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]
    injected_error = RuntimeError(f"{failure} unavailable")
    if failure == "stale":
        assert (
            client.patch(
                f"/api/experiments/{experiment_id}",
                headers={
                    "Idempotency-Key": str(uuid4()),
                    "If-Match": client.get(f"/api/experiments/{experiment_id}").headers["ETag"],
                },
                json={"name": "Changed"},
            ).status_code
            == 200
        )
    elif failure == "retired":
        assert (
            _design_edit(
                client, experiment_id, "design-units", {"units": [{"id": unit_id, "retire": True}]}
            ).status_code
            == 200
        )
    elif failure == "revoked":
        with Session(engine) as db:
            db.get(
                WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
            ).is_active = False
            db.commit()
    elif failure == "demoted":
        with Session(engine) as db:
            membership = db.get(
                WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
            )
            membership.role_id = db.query(Role.id).filter_by(name="viewer").scalar()
            db.commit()
    elif failure == "archived":
        with Session(engine) as db:
            db.get(Experiment, experiment_id).status = "archived"
            db.commit()
    elif failure == "capacity":
        with Session(engine) as db:
            db.add_all(
                Run(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    experiment_id=experiment_id,
                    name=f"Existing home {index}",
                    status="completed",
                )
                for index in range(500)
            )
            db.commit()
    elif failure == "flag_at_commit":
        original_run = IngestionPipeline.run

        def disable_after_science(self, **kwargs):
            result = original_run(self, **kwargs)
            monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "false")
            return result

        monkeypatch.setattr(IngestionPipeline, "run", disable_after_science)
    elif failure == "flag":
        monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "false")
    elif failure == "audit":
        monkeypatch.setattr(
            experiments,
            "stage_required_audit",
            lambda *args, **kwargs: (_ for _ in ()).throw(injected_error),
        )
    elif failure == "lease":
        monkeypatch.setattr(
            "app.workers.ingestion.fenced_job_move",
            lambda *args, **kwargs: (_ for _ in ()).throw(injected_error),
        )
    before = _counts(engine)
    with Session(engine) as db:
        run_id = db.query(IngestionUploadDestination.run_id).filter_by(job_id=job_id).scalar()
        with pytest.raises(exception_type) as refused:
            IngestionWorker(
                db, pipeline_cls=IngestionPipeline, heartbeat_session_factory=None
            ).run_once()
    if failure in {"audit", "lease"}:
        assert refused.value is injected_error
    elif isinstance(refused.value, UploadDestinationError):
        assert refused.value.code == "upload_destination_unavailable"
    with Session(engine) as db:
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id is None
        assert db.get(Run, run_id).experiment_id is None
        assert db.get(Run, run_id).data_revision == 0
        assert db.query(ExperimentUnitBinding).count() == 0
        assert db.query(Measurement).filter_by(run_id=run_id).count() == 0
        assert db.get(Experiment, experiment_id).status == (
            "archived" if failure == "archived" else "planned"
        )
        failed_job = db.get(IngestionJob, job_id)
        assert failed_job.status != "completed"
        if failure == "empty":
            assert failed_job.error_detail["code"] == "no_columns_matched_metric_catalog"
            assert failed_job.step_details["parse"]["total_rows"] == 1
    assert _counts(engine)[1:3] == before[1:3]


def test_destination_upload_is_new_run_only_and_private(planning, monkeypatch, tmp_path):
    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    for data in ({"run_id": str(uuid4())}, {"force_reprocess": "true"}):
        assert _destination_upload(client, experiment_id, unit_id, **data).status_code == 422
    with Session(engine) as db:
        membership = db.get(
            WorkspaceMembership, membership_id(DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID)
        )
        membership.role_id = db.query(Role.id).filter_by(name="viewer").scalar()
        db.commit()
    assert _destination_upload(client, experiment_id, str(uuid4())).status_code == 404
    assert _destination_upload(client, experiment_id, unit_id).status_code == 403


@pytest.mark.parametrize("credential", ["revoked_session", "lapsed_session", "rotated_key"])
def test_destination_upload_rechecks_original_credential(
    planning, monkeypatch, tmp_path, credential, api_client
):

    client, engine, actor, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    if credential == "rotated_key":
        service_id = uuid4()
        with Session(engine) as db:
            db.add(ServicePrincipal(id=service_id, name="Uploader", api_key_hash="f" * 64))
            db.flush()
            db.add(
                WorkspaceMembership(
                    workspace_id=DEVELOPMENT_SANDBOX_ID,
                    service_principal_id=service_id,
                    role_id=db.query(Role.id).filter_by(name="technician").scalar(),
                )
            )
            db.commit()
        actor = Principal(
            id=service_id,
            display_name="Uploader",
            principal_type="service",
            roles=[],
            credential_type="api_key",
            api_key_hash="f" * 64,
            active_workspace=actor.active_workspace,
        )
        api_client(principal=actor, client=client)
    else:
        with Session(engine) as db:
            actor.session_id = uuid4()
            db.add(UserSession(id=actor.session_id, user_id=actor.id, current_token_id=uuid4().hex))
            db.commit()
        actor.credential_type = "session"
        actor.credential_expires_at = datetime.now(timezone.utc) + timedelta(seconds=60)
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    if credential == "rotated_key":
        with Session(engine) as db:
            db.get(ServicePrincipal, actor.id).api_key_hash = "e" * 64
            db.commit()
    elif credential == "revoked_session":
        with Session(engine) as db:
            revoke_family(db, actor.session_id)
            db.commit()
    else:
        with Session(engine) as db:
            lapse_family(db, actor.session_id)
            db.commit()
    with Session(engine) as db:
        run_id = (
            db.query(IngestionUploadDestination.run_id)
            .filter_by(job_id=queued.json()["job_id"])
            .scalar()
        )
        with pytest.raises(UploadDestinationError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with Session(engine) as db:
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id is None
        assert db.get(Run, run_id).experiment_id is None
        assert db.get(Run, run_id).data_revision == 0
        assert db.query(Measurement).filter_by(run_id=run_id).count() == 0


def test_destination_upload_intent_and_lineage_are_immutable(planning, monkeypatch, tmp_path):

    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    with Session(engine) as db:
        intent = (
            db.query(IngestionUploadDestination).filter_by(job_id=queued.json()["job_id"]).one()
        )
        params = {"intent": intent.id, "job": intent.job_id, "source": intent.data_source_id}
        other = Run(workspace_id=DEVELOPMENT_SANDBOX_ID, name="Another run", status="draft")
        db.add(other)
        db.flush()
        params["run"] = other.id
        db.commit()
    for statement, state in (
        (
            "UPDATE ingestion_upload_destinations SET expected_record_revision=999 WHERE id=:intent",
            "23514",
        ),
        (
            "UPDATE ingestion_jobs SET step_details=step_details #- '{worker,destination_intent_id}' WHERE id=:job",
            "23514",
        ),
        ("UPDATE data_sources SET run_id=:run WHERE id=:source", "23514"),
    ):
        with engine.connect() as connection:
            with pytest.raises(DBAPIError) as failure:
                connection.execute(text(statement), params)
            assert failure.value.orig.sqlstate == state
            connection.rollback()


def test_destination_upload_competing_queue_keeps_one_binding(planning, monkeypatch, tmp_path):

    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    first = _destination_upload(client, experiment_id, unit_id)
    second = _destination_upload(client, experiment_id, unit_id)
    assert first.status_code == second.status_code == 202
    with Session(engine) as db:
        first_run = (
            db.query(IngestionUploadDestination.run_id)
            .filter_by(job_id=first.json()["job_id"])
            .scalar()
        )
        second_run = (
            db.query(IngestionUploadDestination.run_id)
            .filter_by(job_id=second.json()["job_id"])
            .scalar()
        )
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
        with pytest.raises(UploadDestinationError):
            IngestionWorker(db, heartbeat_session_factory=None).run_once()
    with Session(engine) as db:
        assert db.get(ExperimentDesignUnit, unit_id).current_run_id == first_run
        assert db.get(Run, second_run).experiment_id is None
        assert db.query(ExperimentUnitBinding).count() == 1
        assert db.query(Measurement).filter_by(run_id=first_run).count() == 2
        assert db.query(Measurement).filter_by(run_id=second_run).count() == 0


@pytest.mark.parametrize("mismatch", ["principal_id", "result_id", "operation"])
def test_destination_upload_receipt_identity_guard(planning, monkeypatch, tmp_path, mismatch):

    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    with Session(engine) as db:
        original = (
            db.query(IngestionUploadDestination).filter_by(job_id=queued.json()["job_id"]).one()
        )
        receipt = db.get(CommandReceipt, original.receipt_id)
        intent_values = {
            column.name: getattr(original, column.name) for column in original.__table__.columns
        }
        receipt_values = {
            column.name: getattr(receipt, column.name) for column in receipt.__table__.columns
        }
        receipt_values.update(id=uuid4(), idempotency_key=str(uuid4()))
        receipt_values[mismatch] = "experiments.bind" if mismatch == "operation" else uuid4()
        intent_values["receipt_id"] = receipt_values["id"]
        db.execute(
            IngestionUploadDestination.__table__.delete().where(
                IngestionUploadDestination.id == original.id
            )
        )
        parent = db.get(
            CommandReceiptExperiment,
            (original.receipt_id, original.experiment_id, original.workspace_id),
        )
        db.execute(CommandReceipt.__table__.insert().values(**receipt_values))
        db.execute(
            CommandReceiptExperiment.__table__.insert().values(
                receipt_id=receipt_values["id"],
                experiment_id=parent.experiment_id,
                workspace_id=parent.workspace_id,
                record_revision=parent.record_revision,
                context_revision=parent.context_revision,
            )
        )
        db.execute(IngestionUploadDestination.__table__.insert().values(**intent_values))
        with pytest.raises(DBAPIError) as failure:
            db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        assert failure.value.orig.sqlstate == "23514"
        assert "initiating receipt" in str(failure.value.orig)
        db.rollback()


@pytest.mark.parametrize("outcome", ["published", "exhausted", "bookkeeping_failed"])
def test_destination_upload_accounts_retained_volume(planning, monkeypatch, tmp_path, outcome):

    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    _upload_capacity(engine, tmp_path, minimum_free_bytes=2**62 if outcome == "exhausted" else 0)
    if outcome == "bookkeeping_failed":

        def fail_accounting(*args, **kwargs):
            raise RuntimeError("accounting unavailable")

        monkeypatch.setattr(upload_files, "finish_retained_upload", fail_accounting)
    etag = client.get(f"/api/experiments/{experiment_id}").headers["ETag"]
    queued = _destination_upload(client, experiment_id, unit_id, key="capacity-upload", etag=etag)
    if outcome == "exhausted":
        assert queued.status_code == 409, queued.text
        assert queued.json()["detail"]["code"] == "retained_capacity_exhausted"
        assert not list(tmp_path.iterdir())
    else:
        assert queued.status_code == 202, queued.text
        with Session(engine) as db:
            uploaded = db.query(UploadedFile).one()
            assert (
                tmp_path / uploaded.file_path
            ).read_bytes() == b"Time (h),OD 600\n0,0.1\n1,0.2\n"
        if outcome == "published":
            replay = _destination_upload(
                client, experiment_id, unit_id, key="capacity-upload", etag=etag
            )
            assert replay.status_code == 202 and replay.json() == queued.json()
    with Session(engine) as db:
        reservations = (
            db.query(ScientificStorageReservation)
            .order_by(ScientificStorageReservation.created_at)
            .all()
        )
        if outcome == "published":
            assert [row.state for row in reservations] == ["published"]
            assert db.get(RetainedStorageCapacity, 1).reserved_bytes == 0
        elif outcome == "exhausted":
            assert reservations == []
        else:
            assert [row.state for row in reservations] == ["active"]
            assert db.get(RetainedStorageCapacity, 1).reserved_bytes == len(
                b"Time (h),OD 600\n0,0.1\n1,0.2\n"
            )


def test_destination_upload_source_lock_precedes_run(planning, monkeypatch, tmp_path):

    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    queued = _destination_upload(client, experiment_id, unit_id)
    assert queued.status_code == 202, queued.text
    with Session(engine) as db:
        intent = (
            db.query(IngestionUploadDestination).filter_by(job_id=queued.json()["job_id"]).one()
        )
        source_id, run_id = intent.data_source_id, intent.run_id
    source_wait = Event()

    def detect_source_lock(connection, cursor, statement, parameters, context, many):
        if "FROM data_sources" in statement and "FOR UPDATE" in statement:
            source_wait.set()

    def execute_worker():
        with Session(engine) as db:
            return IngestionWorker(db, heartbeat_session_factory=None).run_once()

    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as writer:
        writer.query(DataSource).filter_by(id=source_id).with_for_update().one()
        event.listen(engine, "before_cursor_execute", detect_source_lock)
        try:
            future = pool.submit(execute_worker)
            assert source_wait.wait(5)
            writer.query(Run).filter_by(id=run_id).with_for_update(nowait=True).one()
            assert not future.done()
            writer.commit()
            assert future.result(timeout=10) is not None
        finally:
            event.remove(engine, "before_cursor_execute", detect_source_lock)


def test_small_upload_reserves_its_own_size(planning, monkeypatch, tmp_path):
    client, engine, _, _, _ = _destination_fixture(planning, monkeypatch, tmp_path)
    _upload_capacity(engine, tmp_path, minimum_free_bytes=100)
    monkeypatch.setattr(
        "app.services.retained_storage.os.statvfs",
        lambda _: SimpleNamespace(f_bavail=1000, f_frsize=1),
    )
    response = client.post(
        "/api/upload",
        headers={"Idempotency-Key": str(uuid4())},
        data={"timezone": "UTC"},
        files={
            "file": (
                "small.csv",
                b"Time (h),OD 600\n0,0.1\n1,0.2\n2,0.3\n3,0.4\n",
                "text/csv",
            ),
        },
    )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "pending"


def _reservation_ledger(engine):
    with Session(engine) as db:
        reservations = [
            (row.state, row.remaining_bytes) for row in db.query(ScientificStorageReservation)
        ]
        return reservations, db.get(RetainedStorageCapacity, 1).reserved_bytes


def _reconcile(engine, tmp_path):
    return [
        result.outcome
        for result in reconcile_upload_reservations(
            engine, storage_root=tmp_path, older_than=timedelta(0), apply=True
        )
    ]


@pytest.mark.parametrize("route", ["destination", "plain"])
def test_reconciler_publishes_an_upload_whose_finish_failed(
    planning, monkeypatch, tmp_path, caplog, route
):
    client, engine, _, experiment_id, unit_id = _destination_fixture(
        planning, monkeypatch, tmp_path
    )
    _upload_capacity(engine, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(
            upload_files,
            "finish_retained_upload",
            Mock(side_effect=RuntimeError("accounting unavailable")),
        )
        if route == "destination":
            response = _destination_upload(client, experiment_id, unit_id, content=PLAIN_CSV)
        else:
            response = _plain_upload(client)
    assert response.status_code == 202, response.text
    assert _reservation_ledger(engine) == ([("active", len(PLAIN_CSV))], len(PLAIN_CSV))
    warning = next(
        record for record in caplog.records if "requires reconciliation" in record.getMessage()
    )
    assert str(warning.exc_info[1]) == "accounting unavailable"

    assert _reconcile(engine, tmp_path) == ["published"]
    assert _reservation_ledger(engine) == ([("published", 0)], 0)


def test_reconciler_abandons_an_upload_whose_abandon_failed(planning, monkeypatch, tmp_path):
    client, engine, _, _, _ = _destination_fixture(planning, monkeypatch, tmp_path)
    _upload_capacity(engine, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(upload, "enqueue_ingestion_job", Mock(side_effect=ValueError("bad upload")))
        patch.setattr(
            upload_files,
            "abandon_retained_upload",
            Mock(side_effect=RuntimeError("accounting unavailable")),
        )
        response = _plain_upload(client)
    assert response.status_code == 500, response.text
    assert _reservation_ledger(engine) == ([("active", len(PLAIN_CSV))], len(PLAIN_CSV))
    assert not list(tmp_path.rglob("*.csv*"))

    assert _reconcile(engine, tmp_path) == ["abandoned"]
    assert _reservation_ledger(engine) == ([("abandoned", 0)], 0)


def test_reconciler_removes_the_file_of_an_upload_that_died_after_publishing_it(
    planning, monkeypatch, tmp_path
):
    client, engine, _, _, _ = _destination_fixture(planning, monkeypatch, tmp_path)
    _upload_capacity(engine, tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(upload, "enqueue_ingestion_job", Mock(side_effect=ValueError("bad upload")))
        patch.setattr(upload_commands, "cleanup_upload_file", Mock())
        patch.setattr(upload_files, "abandon_retained_upload", Mock())
        response = _plain_upload(client)
    assert response.status_code == 500, response.text
    assert [path.name for path in tmp_path.rglob("*.csv")] == ["plain.csv"]

    with Session(engine) as db:
        request_id = db.query(ScientificStorageReservation).one().request_id
    assert [
        (result.request_id, result.outcome, result.removed_paths)
        for result in reconcile_upload_reservations(
            engine, storage_root=tmp_path, older_than=timedelta(0), apply=True
        )
    ] == [(request_id, "abandoned", (f"{request_id}/plain.csv", f"{request_id}"))]
    assert not list(tmp_path.rglob("*.csv"))
    assert not (tmp_path / str(request_id)).exists()
    assert _reservation_ledger(engine) == ([("abandoned", 0)], 0)
