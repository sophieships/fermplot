"""Metric mapping writes re-check live workspace authority before they commit (#1362)."""

import pytest
from fastapi import Depends

from app.core.authorization import require_workspace_role, require_workspace_technician
from app.db.database import SessionLocal
from app.models.domain import AuditLog, CommandReceipt, MetricMapping, Role, WorkspaceMembership
from app.schemas.auth import Principal
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    keyed,
    prepare_ingest_env,
    seed_mapping,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

_admitted = require_workspace_role("technician")


def _change_membership_after_admission(change: str):
    def dependency(actor: Principal = Depends(_admitted)) -> Principal:
        with SessionLocal() as db:
            membership = db.query(WorkspaceMembership).filter(
                WorkspaceMembership.workspace_id == INGEST_WORKSPACE_ID,
                WorkspaceMembership.service_principal_id == actor.id,
            )
            if change == "removed":
                membership.update({"is_active": False})
            else:
                viewer = db.query(Role.id).filter(Role.name == "viewer").scalar()
                membership.update({"role_id": viewer})
            db.commit()
        return actor

    return dependency


def _committed_state(mapping_id) -> tuple:
    with SessionLocal() as db:
        mapping = db.get(MetricMapping, mapping_id)
        return (
            mapping.measurement_type_id,
            mapping.is_confirmed,
            mapping.updated_at,
            db.query(AuditLog).filter(AuditLog.target_id == str(mapping_id)).count(),
            db.query(CommandReceipt).count(),
        )


@pytest.mark.parametrize(
    ("change", "status", "detail"),
    [
        ("removed", 404, {"code": "not_found"}),
        ("downgraded", 403, {"code": "workspace_permission_denied"}),
    ],
)
@pytest.mark.parametrize("write", ["update", "confirm"])
def test_metric_mapping_write_is_refused_when_membership_changes_before_commit(
    requires_postgres, client, api_client, monkeypatch, tmp_path, write, change, status, detail
):
    headers = keyed({"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)})
    mapping_id = seed_mapping()
    before = _committed_state(mapping_id)
    api_client(
        overrides={require_workspace_technician: _change_membership_after_admission(change)},
        client=client,
    )

    response = (
        client.patch(
            f"/api/metric-mappings/{mapping_id}",
            json={"measurement_type_code": "glucose", "confirm": True},
            headers=headers,
        )
        if write == "update"
        else client.post(f"/api/metric-mappings/{mapping_id}/confirm", headers=headers)
    )

    assert response.status_code == status, response.text
    assert response.json() == {"detail": detail}
    assert _committed_state(mapping_id) == before
