"""Reversing a remap restores the mapping's unit state and the rows it produced (#1745)."""

from uuid import UUID

import pytest

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementNormalized, MetricMapping
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import create_run, ingest, keyed, prepare_ingest_env

pytestmark = pytest.mark.integration


def _mapping(db, source_id: str) -> MetricMapping:
    return (
        db.query(MetricMapping)
        .filter(MetricMapping.data_source_id == UUID(source_id), MetricMapping.column_name == "pH")
        .one()
    )


def _state(source_id: str, run_id: UUID) -> dict:
    with SessionLocal() as db:
        mapping = _mapping(db, source_id)
        normalized = db.query(MeasurementNormalized).filter(
            MeasurementNormalized.metric_mapping_id == mapping.id
        )
        curated = db.query(Measurement).filter(
            Measurement.run_id == run_id,
            Measurement.measurement_type_id == mapping.measurement_type_id,
        )
        return {
            "mapping": {
                "measurement_type_id": mapping.measurement_type_id,
                "unit_id": mapping.unit_id,
                "unit_resolution": mapping.unit_resolution,
                "unit_symbol_raw": mapping.unit_symbol_raw,
                "resolution_method": mapping.resolution_method,
                "confidence": mapping.confidence,
                "candidates": mapping.candidates_json or [],
                "is_confirmed": mapping.is_confirmed,
            },
            "normalized": sorted(
                (
                    row.time_hours,
                    row.value_numeric,
                    row.unit_id,
                    row.unit_resolution,
                    row.quality,
                    row.validation_flags,
                )
                for row in normalized
            ),
            "curated": sorted(
                (row.time_hours, row.value_numeric, row.unit_id, row.quality) for row in curated
            ),
        }


def _run_worker() -> None:
    with SessionLocal() as db:
        IngestionWorker(db, heartbeat_session_factory=None).run_once()


def _completed(client, headers, response) -> dict:
    assert response.status_code == 202, response.text
    _run_worker()
    job = client.get(response.headers["Location"], headers=headers)
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "completed", job.json()
    return job.json()


def test_reversing_a_unit_remap_restores_a_confirmed_unitless_mapping_and_its_rows(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    headers = {"X-Api-Key": api_key}
    run_id = create_run("Remap reversal units")
    source_id = ingest(
        client,
        api_key,
        "remap-units.csv",
        "Time (h),Glucose (g/L),pH\n0,13.0,7.0\n2,15.0,6.8\n",
        run_id,
    )["data_source_id"]
    with SessionLocal() as db:
        mapping_id = _mapping(db, source_id).id
    confirmed = client.post(
        f"/api/metric-mappings/{mapping_id}/confirm", json={}, headers=keyed(headers)
    )
    assert confirmed.status_code == 200, confirmed.text
    before = _state(source_id, run_id)
    assert before["mapping"]["unit_id"] is None
    assert before["mapping"]["is_confirmed"] is True
    assert before["curated"]

    remap = _completed(
        client,
        headers,
        client.post(
            f"/api/curation/data-sources/{source_id}/columns/remap-metric",
            json={
                "column_name": "pH",
                "measurement_type_code": "ph",
                "unit_symbol": "g/L",
                "reason": "Wrong unit",
            },
            headers=keyed(headers),
        ),
    )
    assert _state(source_id, run_id)["mapping"]["unit_resolution"] == "resolved"

    _completed(
        client,
        headers,
        client.post(
            f"/api/curation/actions/{remap['curation_action_id']}/reverse",
            json={"reason": "Restore the unitless pH mapping"},
            headers=keyed(headers),
        ),
    )

    assert _state(source_id, run_id) == before
