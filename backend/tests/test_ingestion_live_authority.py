"""Ingestion retry and reprocess re-check live workspace authority before they commit (#1359)."""

from uuid import uuid4

import pytest

from app.core.authorization import require_workspace_technician
from app.db.database import SessionLocal
from app.models.domain import CommandReceipt, IngestionJob
from tests.unit_resolution_support import (
    authorize_ingest_api_key,
    keyed,
    membership_removed_after_admission,
    seed_failed_source,
)

pytestmark = [pytest.mark.integration, pytest.mark.core]


def _committed_state() -> tuple:
    with SessionLocal() as db:
        return (
            sorted((str(job.id), job.status, job.job_attempt) for job in db.query(IngestionJob)),
            db.query(CommandReceipt).count(),
        )


@pytest.mark.parametrize("write", ["retry", "reprocess"])
def test_ingestion_write_is_refused_when_membership_is_removed_before_commit(
    requires_postgres, client, api_client, monkeypatch, write
):
    api_key = f"ingestion-live-authority-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, api_key, role="technician")
    _run_id, source_id, [job_id] = seed_failed_source("source_file_missing")
    target = job_id if write == "retry" else source_id
    before = _committed_state()

    api_client(
        overrides={require_workspace_technician: membership_removed_after_admission("technician")},
        client=client,
    )
    response = client.post(
        f"/api/ingestions/{target}/{write}", headers=keyed({"X-Api-Key": api_key})
    )

    assert response.status_code == 404, response.text
    assert response.json() == {"detail": {"code": "not_found"}}
    assert _committed_state() == before
