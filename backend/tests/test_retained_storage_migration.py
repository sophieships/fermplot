"""Populated operator-audit upgrade and real measured capacity application."""

import json
from time import monotonic
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.domain import (
    AuditLog,
    RetainedStorageCapacity,
    ScientificStorageBudget,
    TargetType,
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
from tests.migration_fixtures import _alembic, prepared_target

pytestmark = pytest.mark.integration

_INSERT_AUDIT = text(
    "INSERT INTO audit_logs (actor, action, target_type, target_id, after_json)"
    " VALUES ('Synthetic operator', 'create', :target_type, :target_id, CAST(:after AS jsonb))"
)


def test_storage_upgrade_preserves_audit_history_and_applies_measured_capacity(
    guarded_database, tmp_path
):
    target = prepared_target(guarded_database, "storage", "response_jobs_20260905_01")
    engine = create_engine(target.migration_database_url)
    workspace_id = uuid4()
    try:
        with Session(engine) as db:
            db.add(
                Workspace(id=workspace_id, slug=f"storage-{workspace_id}", name="Storage fixture")
            )
            db.flush()
            for kind in (TargetType.RUN, TargetType.PILOT_CATALOGUE_PLAN, TargetType.RESPONSE_JOB):
                db.execute(
                    _INSERT_AUDIT,
                    {
                        "target_type": kind.value,
                        "target_id": str(uuid4()),
                        "after": json.dumps({"fixture": True}),
                    },
                )
            db.commit()
            original = db.execute(
                text(
                    "SELECT id, event_time, actor, target_type, target_id FROM audit_logs ORDER BY id"
                )
            ).all()
        upgraded = _alembic(target, "upgrade", "storage_ops_20260905_01")
        assert upgraded.returncode == 0, upgraded.stderr
        head = _alembic(target, "upgrade", "head")
        assert head.returncode == 0, head.stderr
        checked = _alembic(target, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
        with Session(engine) as db:
            assert (
                db.execute(
                    text(
                        "SELECT id, event_time, actor, target_type, target_id FROM audit_logs ORDER BY id"
                    )
                ).all()
                == original
            )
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
            capacity = db.get(RetainedStorageCapacity, 1)
            budget = db.get(ScientificStorageBudget, workspace_id)
            assert capacity.volume_device == tmp_path.stat().st_dev
            assert capacity.reserved_bytes == budget.reserved_bytes == budget.accounted_bytes == 0
            assert budget.retained_limit_bytes == plan.retained_limit_bytes
            audits = list(
                db.scalars(select(AuditLog).where(AuditLog.target_type == "retained_storage"))
            )
            assert {row.target_id for row in audits} == {"capacity:1", f"budget:{workspace_id}"}
            assert (
                db.execute(
                    text(
                        "SELECT id, event_time, actor, target_type, target_id FROM audit_logs ORDER BY id LIMIT 3"
                    )
                ).all()
                == original
            )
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
            assert db.query(AuditLog).count() == 5
        with Session(engine) as db, pytest.raises(DBAPIError):
            db.execute(
                text(
                    "UPDATE retained_storage_capacity SET volume_device=volume_device+1 WHERE id=1"
                )
            )
    finally:
        engine.dispose()
