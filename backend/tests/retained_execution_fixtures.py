"""Shared retained scalar setup, preparation and publication fixtures."""

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from app.core import capabilities
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    DataSource,
    Measurement,
    MeasurementType,
    RetainedStorageCapacity,
    Run,
    ScientificStorageBudget,
    Unit,
    UnitAlias,
    UploadedFile,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.schemas.scientific_specs import ScientificSpecV1
from app.services import retained_execution as execution
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.retained_storage import reserve_scientific_storage, retained_file_exclusion

from tests.scientific_read_fixtures import establish_scientific_read_fixture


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


@pytest.fixture
def scalar_fixture(guarded_database, monkeypatch, tmp_path, request):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    monkeypatch.setattr(
        capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "responses"})
    )
    engine = create_engine(guarded_database.database_url)
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Synthetic retained computation tester",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=DEVELOPMENT_SANDBOX_ID, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    with Session(engine) as db:
        seed_development(db)
        metric = db.scalar(select(MeasurementType).where(MeasurementType.code == "glucose"))
        metric.is_reviewed = True
        metric.default_unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "g/L"))
        run = Run(
            id=uuid4(),
            workspace_id=DEVELOPMENT_SANDBOX_ID,
            name="Synthetic retained fixture",
            origin_ts_utc=datetime(2026, 1, 1, tzinfo=timezone.utc),
            origin_kind="declared",
        )
        db.add(run)
        db.flush()
        for index, (value, quality) in enumerate(
            ((1.0, "good"), (3.0, "good"), (8.0, "bad"), (math.nan, "good"))
        ):
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=run.workspace_id,
                    run_id=run.id,
                    measurement_type_id=metric.id,
                    measurement_type_version=metric.current_version,
                    unit_id=metric.default_unit_id,
                    time_hours=float(index),
                    ts_utc=(run.origin_ts_utc + timedelta(hours=index + request.param))
                    if hasattr(request, "param")
                    else None,
                    value_numeric=value,
                    quality=quality,
                )
            )
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run.id])
        source = db.scalar(select(DataSource).where(DataSource.run_id == run.id))
        path = tmp_path / str(source.id) / "input.csv"
        path.parent.mkdir()
        path.write_bytes(b"synthetic fixture source: 1,3,8,NaN\n")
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
        measurement = hashlib.sha256(
            b"Synthetic test quota, not production capacity approval"
        ).hexdigest()
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=measurement,
            )
        )
        db.add(
            ScientificStorageBudget(
                workspace_id=run.workspace_id,
                retained_limit_bytes=64 * 1024**2,
                accounted_bytes=0,
                reserved_bytes=0,
                measurement_digest=measurement,
            )
        )
        db.commit()
        metrics = list(db.scalars(select(MeasurementType)))
        units = list(db.scalars(select(Unit)))
        aliases = list(db.scalars(select(UnitAlias)))
        plan = PilotCataloguePlan.model_validate_json(
            json.dumps(
                {
                    "schema_version": 1,
                    "expected_catalogue_digest": catalogue_snapshot(metrics, units, aliases)[
                        "catalogue_digest"
                    ],
                    "reviewer": "Synthetic fixture author",
                    "reviewed_at": datetime.now(timezone.utc).isoformat(),
                    "metrics": [
                        {
                            "metric_id": str(metric.id),
                            "canonical_unit_id": str(metric.default_unit_id),
                            "dimensionless": False,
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
        fixture = SimpleNamespace(
            engine=engine,
            actor=actor,
            run_id=run.id,
            spec=spec,
            plan=plan,
            root=tmp_path,
            source_path=path,
        )
    try:
        yield fixture
    finally:
        engine.dispose()


def prepare(fixture, guard=None):
    reservation_id = reserve_scientific_storage(
        fixture.engine,
        fixture.actor,
        request_id=uuid4(),
        attempt_id=uuid4(),
        max_bytes=8 * 1024**2,
        storage_root=fixture.root,
    )
    guard = guard or SyntheticAttemptGuard()
    prepared = execution.prepare_retained_scalar(
        fixture.engine,
        fixture.actor,
        fixture.run_id,
        fixture.spec,
        reservation_id,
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
            publication = execution.begin_retained_publication(
                db, fixture.actor, prepared, storage_root=fixture.root
            )
            return execution.publish_retained_scalar(db, publication, guard)
