"""Shared retained scalar setup, preparation and publication fixtures."""

import hashlib
import json
import math
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.db.engines import create_utc_engine
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    Acquisition,
    DataSource,
    MeasurementChannel,
    MeasurementType,
    RetainedStorageCapacity,
    Run,
    ScientificStorageBudget,
    Unit,
    UploadedFile,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.acquisitions import ensure_source_segment
from app.services.audit_context import AuditContext
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.jobs import NewJob, enqueue_unreceipted
from app.services.measurement_channels import write_generation_channels
from app.services.retained_execution import prepare_retained_scalar
from app.services.retained_publication import begin_retained_publication, publish_retained_execution
from app.services.retained_reservation import ScalarReservation
from app.services.retained_storage import retained_file_exclusion
from app.workers.job_queue import claim
from app.workers.response_control import RESPONSE_KIND
from tests.database_snapshots import StartingState, restored
from tests.scientific_read_fixtures import (
    curated_measurement,
    establish_scientific_read_fixture,
    stage_fixture_readings,
    unpack_channel_points,
)


class SyntheticAttemptGuard:
    def __init__(self):
        self.connection = None
        self.closed = False
        self.cancelled = False
        self.checks = 0
        self.fenced = False

    def register_backend(self, connection):
        self.connection = connection
        assert connection.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
        assert (
            connection.execute(text("SHOW transaction_isolation")).scalar_one() == "repeatable read"
        )
        self.pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()

    def clear_backend(self):
        assert self.connection is None or self.connection.closed
        self.closed = True

    def check_active(self):
        self.checks += 1
        if self.cancelled:
            raise RuntimeError("synthetic attempt cancelled")

    def fence_publication(self, db):
        self.check_active()
        assert self.closed
        self.fenced = True


def retained_run(
    db,
    metric,
    *,
    name,
    experiment_id=None,
    unit_id=None,
    hours_offset=None,
    workspace_id=DEVELOPMENT_SANDBOX_ID,
):
    """Add a declared-origin run with the four readings (1, 3, 8 bad, NaN) retained tests compute over."""
    run = Run(
        id=uuid4(),
        workspace_id=workspace_id,
        experiment_id=experiment_id,
        name=name,
        origin_ts_utc=datetime(2026, 1, 1, tzinfo=timezone.utc),
        origin_kind="declared",
    )
    db.add(run)
    db.flush()
    for index, (value, quality) in enumerate(
        ((1.0, "good"), (3.0, "good"), (8.0, "bad"), (math.nan, "good"))
    ):
        reading = curated_measurement(
            run,
            metric,
            time_hours=float(index),
            value=value,
            quality=quality,
            ts_utc=None
            if hours_offset is None
            else run.origin_ts_utc + timedelta(hours=index + hours_offset),
        )
        if unit_id is not None:
            reading.unit_id = unit_id
        stage_fixture_readings(db, reading)
    return run


def attach_retained_source(db, run, tmp_path, *, coordinate_frame="absolute_utc", quota=True):
    """Retain the synthetic time-series files and optionally reserve storage for the run."""
    establish_scientific_read_fixture(db, run_ids=[run.id], coordinate_frame=coordinate_frame)
    sources = db.scalars(
        select(DataSource).where(
            DataSource.run_id == run.id, DataSource.source_kind == "timeseries"
        )
    ).all()
    for index, source in enumerate(sources):
        path = tmp_path / str(source.id) / "input.csv"
        path.parent.mkdir()
        path.write_bytes(
            b"synthetic fixture source: 1,3,8,NaN\n"
            if len(sources) == 1
            else f"synthetic fixture source {index}\n".encode()
        )
        uploaded = UploadedFile(
            id=uuid4(),
            workspace_id=run.workspace_id,
            filename="input.csv",
            file_path=f"{source.id}/input.csv",
            file_size=path.stat().st_size,
        )
        db.add(uploaded)
        db.flush()
        source.uploaded_file_id = uploaded.id
        source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    path = tmp_path / str(sources[0].id) / "input.csv"
    if not quota:
        return path
    digest = hashlib.sha256(b"Synthetic test quota, not production capacity approval").hexdigest()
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
            workspace_id=run.workspace_id,
            retained_limit_bytes=64 * 1024**2,
            accounted_bytes=0,
            reserved_bytes=0,
            measurement_digest=digest,
        )
    )
    return path


def assay_source(db: Session, run: Run, root):
    source = DataSource(
        id=uuid4(),
        workspace_id=run.workspace_id,
        run_id=run.id,
        source_kind="assay",
        source_type="csv_upload",
    )
    path = root / str(source.id) / "assays.csv"
    path.parent.mkdir()
    path.write_bytes(b"synthetic analyser export: 2, < 10\n")
    uploaded = UploadedFile(
        id=uuid4(),
        workspace_id=run.workspace_id,
        filename="assays.csv",
        file_path=f"{source.id}/assays.csv",
        file_size=path.stat().st_size,
    )
    db.add(uploaded)
    db.flush()
    source.uploaded_file_id = uploaded.id
    source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    db.add(source)
    db.flush()
    segment = ensure_source_segment(
        db,
        source,
        channel_key="assay_results",
        channel_kind="assay_results",
        coordinate_frame="sample_collection",
    )
    return source, segment


def retained_allowance(engine, storage_root) -> None:
    """Configure the volume under ``storage_root`` and a sandbox budget so publication can reserve."""
    with Session(engine) as db:
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=storage_root.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest="a" * 64,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=DEVELOPMENT_SANDBOX_ID,
                retained_limit_bytes=64 * 1024**2,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest="a" * 64,
            )
        )
        db.commit()


def shifted_column(
    db: Session,
    channel: MeasurementChannel,
    row_index: int,
    source_unit_id,
    original_value=None,
) -> MeasurementChannel:
    """Move one point from ``channel`` into a new column segment on its acquisition.

    The moved point's source reported ``original_value`` in ``source_unit_id``.
    """
    acquisition = db.get_one(Acquisition, channel.acquisition_id)
    segment = ensure_source_segment(
        db,
        db.get_one(DataSource, channel.data_source_id),
        channel_key="shifted_source_unit",
        channel_kind="parser_column",
        coordinate_frame=acquisition.native_origin["kind"],
        acquisition_id=acquisition.id,
        declared_native_origin=acquisition.native_origin,
    )
    chunks = db.scalars(
        select(MeasurementChannel)
        .where(
            MeasurementChannel.ingestion_job_id == channel.ingestion_job_id,
            MeasurementChannel.acquisition_source_segment_id
            == channel.acquisition_source_segment_id,
        )
        .order_by(MeasurementChannel.chunk_no)
    ).all()
    all_points = unpack_channel_points(chunks)
    kept = [point for point in all_points if point.row_index != row_index]
    (target,) = [point for point in all_points if point.row_index == row_index]
    moved_point = replace(
        target,
        acquisition_source_segment_id=segment.id,
        column_name=segment.channel_key,
        source_unit_id=source_unit_id,
        original_value=original_value,
    )
    db.execute(
        delete(MeasurementChannel)
        .where(
            MeasurementChannel.ingestion_job_id == channel.ingestion_job_id,
            MeasurementChannel.acquisition_source_segment_id
            == channel.acquisition_source_segment_id,
        )
        .execution_options(synchronize_session=False)
    )
    if kept:
        write_generation_channels(db, channel.ingestion_job_id, kept)
    write_generation_channels(db, channel.ingestion_job_id, [moved_point])
    return db.scalars(
        select(MeasurementChannel).where(
            MeasurementChannel.ingestion_job_id == channel.ingestion_job_id,
            MeasurementChannel.acquisition_source_segment_id == segment.id,
        )
    ).one()


def scalar_actor() -> Principal:
    return Principal(
        id=DEVELOPER_USER_ID,
        display_name="Synthetic retained computation tester",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )


def scalar_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")


def _build_scalar(engine, root: Path, param=None) -> dict:
    """Seed one retained run and the reviewed plan that approves its metric."""
    frame = "source_relative" if param == "source_relative" else "absolute_utc"
    with Session(engine) as db:
        seed_development(db)
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        metric.is_reviewed = True
        metric.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
        run = retained_run(
            db,
            metric,
            name="Synthetic retained fixture",
            hours_offset=None if frame == "source_relative" else param,
        )
        path = attach_retained_source(db, run, root, coordinate_frame=frame)
        db.commit()
        plan = PilotCataloguePlan.model_validate_json(
            json.dumps(
                {
                    "schema_version": 2,
                    "expected_catalogue_digest": catalogue_snapshot(*load_bounded_catalogue(db))[
                        "catalogue_digest"
                    ],
                    "reviewer": "Synthetic fixture author",
                    "reviewed_at": datetime.now(timezone.utc).isoformat(),
                    "metrics": [
                        {
                            "metric_id": str(metric.id),
                            "canonical_unit_id": str(metric.default_unit_id),
                            "absent_unit": "withhold",
                            "source_unit_ids": [str(metric.default_unit_id)],
                            "rationale": "Explicit synthetic fixture identity",
                            "conversions": [],
                        }
                    ],
                }
            )
        )
        spec = ScientificSpecV1.model_validate(
            {
                "input": {"metric_id": metric.id, "source_kind": "measurements"},
                "calculation": {"method": "sample_mean:v1"},
                "output": {"unit_id": metric.default_unit_id},
            }
        )
        return {
            "run_id": run.id,
            "spec": spec,
            "plan": plan,
            "source_path": path.relative_to(root),
        }


def open_scalar(engine, root: Path, built: dict) -> SimpleNamespace:
    return SimpleNamespace(
        engine=engine,
        actor=scalar_actor(),
        run_id=built["run_id"],
        spec=built["spec"],
        plan=built["plan"],
        root=root,
        source_path=root / built["source_path"],
    )


def _scalar_state(bench, _built):
    scalar_environment(bench.patch)
    return {"scalar": _build_scalar(bench.engine, bench.root)}


SCALAR = StartingState(("scalar",), _scalar_state, kept=False)


@pytest.fixture
def scalar_fixture(guarded_database, monkeypatch, tmp_path, request):
    """Yield a retained run; the parameter is an hours offset for timestamped readings or ``"source_relative"`` for an elapsed-time-only source."""
    scalar_environment(monkeypatch)
    engine = create_utc_engine(guarded_database.database_url)
    snapshot = restored(request, SCALAR)
    try:
        if snapshot is not None:
            snapshot.copy_files(tmp_path)
            built = snapshot.built["scalar"]
        else:
            built = _build_scalar(engine, tmp_path, getattr(request, "param", None))
        yield open_scalar(engine, tmp_path, built)
    finally:
        engine.dispose()


def refresh_fixture_plan(db: Session, plan: PilotCataloguePlan) -> PilotCataloguePlan:
    """Keep the synthetic approvals and bind them to the current catalog digest."""
    snapshot = catalogue_snapshot(*load_bounded_catalogue(db))
    return plan.model_copy(update={"expected_catalogue_digest": snapshot["catalogue_digest"]})


def claimed_reservation(engine, actor, limit_bytes=8 * 1024**2):
    # Isolated preparation tests do not run the job loop that frees workspace slots.
    kind = replace(RESPONSE_KIND, name="retained_test", slots_per_workspace=None)
    with Session(engine) as db, db.begin():
        job_id = enqueue_unreceipted(db, actor, NewJob(kind=kind.name, max_attempts=1))
        attempt = claim(db, kind, owner="retained-test")
        assert attempt is not None and attempt.job_id == job_id
    return ScalarReservation(job_id, attempt.token, limit_bytes)


def prepare(fixture, guard=None, limit_bytes=8 * 1024**2):
    guard = guard or SyntheticAttemptGuard()
    prepared = prepare_retained_scalar(
        fixture.engine,
        fixture.actor,
        fixture.run_id,
        fixture.spec,
        claimed_reservation(fixture.engine, fixture.actor, limit_bytes),
        guard,
        catalogue_plan=fixture.plan,
        storage_root=fixture.root,
    )
    return prepared, guard


def publish(fixture, prepared, guard):
    with retained_file_exclusion(
        fixture.root, tuple(fixture.root / item.storage_key for item in prepared.file_proofs)
    ):
        with Session(fixture.engine) as db, db.begin():
            publication = begin_retained_publication(
                db, fixture.actor, prepared, storage_root=fixture.root
            )
            return publish_retained_execution(
                db, publication, guard, audit=AuditContext.test(fixture.actor)
            )
