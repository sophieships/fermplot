"""An operator's unconfirmed mapping edit survives a reprocess of its data source (#1790)."""

from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.workers.ingestion import IngestionWorker
from tests import unit_resolution_support as support

pytestmark = pytest.mark.integration


def test_an_unconfirmed_operator_edit_survives_reprocess(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = support.prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = support.create_run("Unconfirmed edit reprocess")
    source_id = support.ingest(
        client, api_key, "edit-reprocess.csv", "Time (h),Glucose (g/L),pH\n0,13.0,7.0\n2,15.0,6.8\n",
        run_id,
    )["data_source_id"]
    edited = support.mapping_for(run_id, "pH")
    assert (edited.unit_id, edited.unit_resolution) == (None, "absent")

    response = client.patch(
        f"/api/metric-mappings/{edited.id}",
        json={"unit_symbol": "g/L"},
        headers=support.keyed(headers),
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_confirmed"] is False
    grams_per_liter = UUID(response.json()["unit"]["id"])

    reprocess = client.post(
        f"/api/ingestions/{source_id}/reprocess", headers=support.keyed(headers)
    )
    assert reprocess.status_code == 202, reprocess.text
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    job = client.get(f"/api/ingestions/{reprocess.json()['id']}", headers=headers)
    assert job.json()["status"] == "completed", job.json()

    kept = support.mapping_for(run_id, "pH")
    assert (
        kept.id, kept.unit_id, kept.unit_resolution, kept.resolution_method, kept.is_confirmed
    ) == (edited.id, grams_per_liter, "resolved", "manual", False)
    rows = support.normalized_rows(run_id, "pH")
    assert rows
    assert {(row.metric_mapping_id, row.original_unit_id) for row in rows} == {
        (edited.id, grams_per_liter)
    }
