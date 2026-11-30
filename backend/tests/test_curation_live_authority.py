"""Curation writes re-check live workspace authority before they commit (#1340)."""

import pytest

from app.core.authorization import require_workspace_scientist
from app.db.database import SessionLocal
from app.models.domain import (
    AuditLog,
    CommandReceipt,
    CurationAction,
    IngestionJob,
    MeasurementPointOverride,
    Run,
)
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import (
    create_run,
    ingest,
    keyed,
    membership_removed_after_admission,
    prepare_ingest_env,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _committed_state(run_id: str) -> tuple:
    with SessionLocal() as db:
        return (
            db.query(CurationAction).count(),
            db.query(CommandReceipt).count(),
            db.query(IngestionJob).count(),
            db.query(AuditLog).count(),
            db.get(Run, run_id).data_revision,
            db.query(MeasurementPointOverride).count(),
        )


def _applied_remap_id(client, headers, path: str, body: dict) -> str:
    queued = client.post(path, json=body, headers=keyed(headers))
    assert queued.status_code == 202, queued.text
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    job = client.get(queued.headers["Location"], headers=headers)
    return job.json()["curation_action_id"]


@pytest.mark.parametrize("write", ["mark-invalid", "edit-value", "remap", "reverse-remap"])
def test_curation_write_is_refused_when_membership_is_removed_before_commit(
    requires_postgres, client, api_client, monkeypatch, tmp_path, write
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Curation live authority")
    source_id = ingest(
        client,
        api_key,
        "live-authority.csv",
        "Time (h),Glucose (g/L)\n0,13.0\n2,15.0\n",
        run_id,
    )["data_source_id"]
    listing = client.get("/api/data/normalized", params={"run_id": run_id}, headers=headers)
    assert listing.status_code == 200, listing.text
    stored = listing.json()["measurements"][0]
    point = {key: stored[key] for key in ("data_source_id", "column_name", "row_index")}
    remap = (
        f"/api/curation/data-sources/{source_id}/columns/remap-metric",
        {"column_name": "Glucose (g/L)", "measurement_type_code": "ph", "reason": "Probe identity"},
    )
    writes = {
        "mark-invalid": (
            "/api/curation/measurements/mark-invalid",
            {"points": [point], "reason": "Probe fouling"},
        ),
        "edit-value": (
            "/api/curation/measurements/edit-value",
            {
                "point": point,
                "measurement_type_id": stored["measurement_type_id"],
                "unit": stored["unit"],
                "reason": "Transcription error",
                "value_numeric": 14.5,
            },
        ),
        "remap": remap,
    }
    if write == "reverse-remap":
        writes[write] = (
            f"/api/curation/actions/{_applied_remap_id(client, headers, *remap)}/reverse",
            {"reason": "Restore the glucose mapping"},
        )
    path, body = writes[write]
    before = _committed_state(run_id)

    api_client(
        overrides={require_workspace_scientist: membership_removed_after_admission("scientist")},
        client=client,
    )
    response = client.post(path, json=body, headers=keyed(headers))

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert _committed_state(run_id) == before
