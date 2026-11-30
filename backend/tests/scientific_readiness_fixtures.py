"""A historical glucose run with a point override, and the readiness inventory and apply helpers."""

from time import monotonic
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    CurationAction,
    MeasurementChannel,
    MeasurementPointOverride,
    MeasurementType,
    MetricMapping,
    Run,
)
from app.services.audit_context import AuditContext
from app.services.scientific_readiness import (
    ReadinessInventory,
    apply_readiness_batch,
    readiness_digest,
)
from tests.unit_resolution_support import create_run, glucose_plan, ingest, prepare_ingest_env

API_KEY = "test-unit-resolution-key"


@pytest.fixture
def historical(requires_postgres, monkeypatch, tmp_path, client):
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path / "uploads"))
    with SessionLocal() as db:
        metric = db.query(MeasurementType).filter_by(code="glucose").one()
        metric.is_reviewed = True
        db.commit()
    run_id = UUID(create_run("historical-readiness"))
    ingest(
        client, api_key, "historical.csv", "Time (h),Glucose (mg/L)\n0,1000\n1,2000\n", str(run_id)
    )
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        channel.unit_evidence = None
        db.query(MetricMapping).update({"is_confirmed": True})
        _override(db, channel, 0, 9.25)
        db.commit()
        return run_id, db.get(Run, run_id).workspace_id, glucose_plan(db)


def _override(db, channel, row_index, value) -> None:
    action = CurationAction(
        id=uuid4(),
        workspace_id=channel.workspace_id,
        action_type="edit_value",
        actor="curator",
        status="applied",
    )
    db.add(action)
    db.flush()
    db.add(
        MeasurementPointOverride(
            curation_action_id=action.id,
            workspace_id=channel.workspace_id,
            data_source_id=channel.data_source_id,
            column_name=channel.column_name,
            row_index=row_index,
            value=value,
        )
    )


def _channel(db, run_id) -> MeasurementChannel:
    return db.scalars(select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)).one()


def _batch(db, historical):
    _, workspace_id, plan = historical
    inventory = ReadinessInventory(db, workspace_id, plan, deadline=monotonic() + 30)
    batches = list(inventory.batches())
    assert len(batches) == 1
    return batches[0]


def _apply(db, batch, plan, *, repair=False, deadline=None):
    return apply_readiness_batch(
        db,
        batch,
        plan,
        expected_digest=readiness_digest(batch.model_dump(mode="json")),
        ctx=AuditContext(actor_name="Readiness test", source="test"),
        reason="Reviewed synthetic evidence",
        enqueue_repair=repair,
        deadline=monotonic() + 10 if deadline is None else deadline,
    )
