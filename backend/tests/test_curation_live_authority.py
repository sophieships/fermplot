"""Curation writes re-check live workspace authority before they commit (#1340)."""

import pytest
from fastapi import Depends

from app.core.authorization import require_workspace_role, require_workspace_scientist
from app.db.database import SessionLocal
from app.models.domain import (
    CommandReceipt,
    CurationAction,
    Measurement,
    Run,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]

_admitted = require_workspace_role("scientist")


def _membership_removed_after_admission(actor: Principal = Depends(_admitted)) -> Principal:
    with SessionLocal() as db:
        db.query(WorkspaceMembership).filter(
            WorkspaceMembership.workspace_id == INGEST_WORKSPACE_ID,
            WorkspaceMembership.service_principal_id == actor.id,
        ).update({"is_active": False})
        db.commit()
    return actor


def _committed_state(run_id: str) -> tuple:
    with SessionLocal() as db:
        return (
            db.query(CurationAction).count(),
            db.query(CommandReceipt).count(),
            db.get(Run, run_id).data_revision,
            sorted(
                (str(row.id), row.quality, row.value_numeric)
                for row in db.query(Measurement).filter(Measurement.run_id == run_id)
            ),
        )


@pytest.mark.parametrize("write", ["mark-invalid", "edit-value"])
def test_curation_write_is_refused_when_membership_is_removed_before_commit(
    requires_postgres, client, api_client, monkeypatch, tmp_path, write
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Curation live authority")
    ingest(
        client, api_key, "live-authority.csv", "Time (h),Glucose (g/L)\n0,13.0\n2,15.0\n", run_id,
    )
    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    assert listing.status_code == 200, listing.text
    measurement_id = listing.json()["measurements"][0]["measurement_id"]
    path, body = {
        "mark-invalid": (
            "/api/curation/measurements/mark-invalid",
            {"measurement_ids": [measurement_id], "reason": "Probe fouling"},
        ),
        "edit-value": (
            f"/api/curation/measurements/{measurement_id}/edit-value",
            {"reason": "Transcription error", "value_numeric": 14.5},
        ),
    }[write]
    before = _committed_state(run_id)

    api_client(
        overrides={require_workspace_scientist: _membership_removed_after_admission},
        client=client,
    )
    response = client.post(path, json=body, headers=keyed(headers))

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert _committed_state(run_id) == before
