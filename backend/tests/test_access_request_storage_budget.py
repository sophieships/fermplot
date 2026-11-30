"""Approval grants the deployment's default retained-storage allowance to the new workspace."""

import json
from time import monotonic
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.domain import RetainedStorageCapacity, ScientificStorageReservation
from app.schemas.retained_storage_configuration import RetainedStoragePlan
from app.services import retained_storage as storage
from app.services import retained_storage_operations as operations
from app.services.retained_storage import RetainedStorageError
from app.services.retained_storage_operations import document_digest, plan_template
from tests.factories.access_requests import commit_access_request
from tests.factories.platform_admins import commit_platform_admin

DIGEST = "a" * 64
FAR = monotonic() + 3600
GIB = 1024**3


@pytest.fixture
def approval(guarded_database, tmp_path, monkeypatch, api_client):
    from app.db.database import get_db

    for name, value in {
        "ENV": "development",
        "AUTH_MODE": "disabled",
        "JWT_SECRET": "retained-approval-suite-secret-of-enough-length",
        "EMAIL_BACKEND": "console",
        "FEATURE_PLANNING_ENABLED": "true",
        "FEATURE_RESPONSES_ENABLED": "true",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        storage.os,
        "statvfs",
        lambda _: SimpleNamespace(f_blocks=64 * GIB, f_bavail=32 * GIB, f_frsize=1),
    )
    engine = create_engine(guarded_database.database_url)

    def session():
        with Session(engine) as db:
            yield db

    operator = commit_platform_admin("Operator", human=True)
    client = api_client(principal=operator, overrides={get_db: session})
    try:
        yield SimpleNamespace(client=client, engine=engine, root=tmp_path)
    finally:
        engine.dispose()


def _configure_capacity(fixture):
    with Session(fixture.engine) as db:
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=fixture.root.stat().st_dev,
                minimum_free_bytes=0,
                reserved_bytes=0,
                measurement_digest=DIGEST,
            )
        )
        db.commit()


def _approve(fixture) -> tuple[UUID, UUID]:
    request_id = commit_access_request(
        email=f"{uuid4().hex}@example.com", organization=f"Lab {uuid4().hex[:8]}"
    )
    response = fixture.client.post(
        f"/api/access-requests/{request_id}/approve", json={"grant_demo_workspace": False}
    )
    assert response.status_code == 200, response.text
    user = response.json()["user"]
    [membership] = user["memberships"]
    return UUID(user["id"]), UUID(membership["workspace_id"])


def _reserve_scalar(fixture, user_id: UUID, workspace_id: UUID) -> UUID:
    from app.schemas.auth import Principal, WorkspaceAccess

    member = Principal(
        id=user_id,
        display_name="Ada Lovelace",
        principal_type="user",
        roles=[],
        registered=True,
        active_workspace=WorkspaceAccess(id=workspace_id, slug="lab", name="Lab", role="admin"),
    )
    return storage.reserve_scientific_storage(
        fixture.engine,
        member,
        request_id=uuid4(),
        attempt_id=uuid4(),
        max_bytes=storage.MAX_RETAINED_BYTES,
        storage_root=fixture.root,
    )


def _budget_audits(fixture, workspace_id: UUID):
    from app.models.domain import AuditLog

    with Session(fixture.engine) as db:
        return list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.target_id == f"budget:{workspace_id}")
                .order_by(AuditLog.id)
            )
        )


def _apply_operator_plan(fixture, workspace_id: UUID, *, limit: int):
    with Session(fixture.engine) as db:
        measurement = operations.measure(
            db, workspace_id=workspace_id, storage_root=fixture.root, deadline=FAR
        )
    template = plan_template(measurement)
    template.update(
        minimum_free_bytes=GIB,
        retained_limit_bytes=limit,
        rationale="Explicit synthetic test allowance, not deployment approval",
    )
    plan = RetainedStoragePlan.model_validate_json(json.dumps(template))
    with storage.retained_file_exclusion(fixture.root, whole_volume=True):
        with Session(fixture.engine) as db, db.begin():
            return operations.apply_plan(
                db,
                plan,
                storage_root=fixture.root,
                expected_digest=document_digest(plan),
                actor="Synthetic operator",
                reason=plan.rationale,
            )


@pytest.mark.integration
def test_approval_grants_the_default_allowance_with_an_audit_row(approval, monkeypatch):
    monkeypatch.setenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", str(8 * GIB))
    _configure_capacity(approval)
    user_id, workspace_id = _approve(approval)

    reservation_id = _reserve_scalar(approval, user_id, workspace_id)

    with Session(approval.engine) as db:
        assert db.get_one(ScientificStorageReservation, reservation_id).workspace_id == workspace_id
    [audit] = _budget_audits(approval, workspace_id)
    assert audit.action == "create"
    assert audit.after_json["retained_limit_bytes"] == 8 * GIB


@pytest.mark.integration
def test_approval_without_a_default_allowance_leaves_the_workspace_unconfigured(
    approval, monkeypatch
):
    monkeypatch.delenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", raising=False)
    _configure_capacity(approval)
    user_id, workspace_id = _approve(approval)

    with pytest.raises(RetainedStorageError) as refused:
        _reserve_scalar(approval, user_id, workspace_id)

    assert refused.value.code == "retained_capacity_unconfigured"
    assert _budget_audits(approval, workspace_id) == []


@pytest.mark.integration
def test_approval_before_capacity_grants_nothing_and_the_first_apply_still_succeeds(
    approval, monkeypatch
):
    monkeypatch.setenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", str(8 * GIB))
    user_id, workspace_id = _approve(approval)
    assert _budget_audits(approval, workspace_id) == []

    applied = _apply_operator_plan(approval, workspace_id, limit=4 * GIB)

    assert applied.applied and applied.budget.retained_limit_bytes == 4 * GIB
    _reserve_scalar(approval, user_id, workspace_id)


@pytest.mark.integration
def test_an_operator_plan_raises_an_automatically_granted_allowance(approval, monkeypatch):
    monkeypatch.setenv("RETAINED_DEFAULT_WORKSPACE_ALLOWANCE_BYTES", str(2 * GIB))
    _configure_capacity(approval)
    user_id, workspace_id = _approve(approval)
    _reserve_scalar(approval, user_id, workspace_id)
    with pytest.raises(RetainedStorageError) as refused:
        _reserve_scalar(approval, user_id, workspace_id)
    assert refused.value.code == "retained_capacity_exhausted"

    applied = _apply_operator_plan(approval, workspace_id, limit=8 * GIB)

    assert applied.applied and applied.budget.retained_limit_bytes == 8 * GIB
    _reserve_scalar(approval, user_id, workspace_id)
    assert [row.action for row in _budget_audits(approval, workspace_id)] == ["create", "update"]
