"""Measured retained storage application holds the capacity device fixed."""

import json
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.domain import (
    AuditLog,
    RetainedStorageCapacity,
    ScientificStorageBudget,
    Workspace,
)
from app.schemas.retained_storage_configuration import RetainedStoragePlan
from app.services.retained_storage import retained_file_exclusion
from app.services.retained_storage_operations import (
    apply_plan,
    document_digest,
    measure,
    plan_template,
)
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


def test_a_measured_capacity_device_cannot_be_changed_by_plain_sql(migrated_engine, tmp_path):
    engine = migrated_engine
    workspace_id = uuid4()
    with Session(engine) as db:
        db.add(Workspace(id=workspace_id, slug=f"storage-{workspace_id}", name="Storage fixture"))
        db.flush()
        db.commit()
        measurement = measure(
            db, workspace_id=workspace_id, storage_root=tmp_path, deadline=monotonic() + 10
        )
    template = plan_template(measurement)
    template.update(
        minimum_free_bytes=1024,
        retained_limit_bytes=1024**2,
        rationale="Explicit synthetic test allowance, not deployment approval",
    )
    plan = RetainedStoragePlan.model_validate_json(json.dumps(template))
    with retained_file_exclusion(tmp_path, whole_volume=True):
        with Session(engine) as db, db.begin():
            applied = apply_plan(
                db,
                plan,
                storage_root=tmp_path,
                expected_digest=document_digest(plan),
                actor="Synthetic operator",
                reason=plan.rationale,
            )
            assert applied.applied
    with Session(engine) as db:
        capacity = db.get_one(RetainedStorageCapacity, 1)
        budget = db.get_one(ScientificStorageBudget, workspace_id)
        assert capacity.volume_device == tmp_path.stat().st_dev
        assert capacity.reserved_bytes == budget.reserved_bytes == budget.accounted_bytes == 0
        assert budget.retained_limit_bytes == plan.retained_limit_bytes
        audits = list(
            db.scalars(select(AuditLog).where(AuditLog.target_type == "retained_storage"))
        )
        assert {row.target_id for row in audits} == {"capacity:1", f"budget:{workspace_id}"}
    with retained_file_exclusion(tmp_path, whole_volume=True):
        with Session(engine) as db, db.begin():
            repeated = apply_plan(
                db,
                plan,
                storage_root=tmp_path,
                expected_digest=document_digest(plan),
                actor="Synthetic operator",
                reason=plan.rationale,
            )
            assert not repeated.applied
    with Session(engine) as db:
        assert db.query(AuditLog).count() == 2
    with Session(engine) as db, pytest.raises(DBAPIError):
        db.execute(
            text("UPDATE retained_storage_capacity SET volume_device=volume_device+1 WHERE id=1")
        )
