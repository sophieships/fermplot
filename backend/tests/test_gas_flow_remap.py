"""Curation remaps check the airflow role and source unit before applying a binding."""

from fractions import Fraction

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MetricMapping, Unit
from app.services.ingestion_pipeline import IngestionPipeline
from tests.unit_resolution_support import (
    create_run,
    curated_codes,
    ingest,
    keyed,
    mapping_for,
    remap_command_counts,
    run_ingestion_worker,
    stored_unit_values,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env

pytestmark = pytest.mark.integration


def test_remap_clears_a_unitless_airflow_to_unit_review(gas_flow_ingest_env, client, monkeypatch):
    run_id = create_run("Remap unitless airflow")
    header = "Air Flow"
    source_id = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id
    )["data_source_id"]
    before = mapping_for(run_id, header)
    headers = {"Authorization": gas_flow_ingest_env}
    response = client.post(
        f"/api/curation/data-sources/{source_id}/columns/remap-metric",
        json={
            "column_name": header,
            "measurement_type_code": "airflow_lpm",
            "clear_unit": True,
            "reason": "Review airflow unit",
            "change_reason": "data_curation",
        },
        headers=keyed(headers),
    )
    assert response.status_code == 202, response.text
    assert mapping_for(run_id, header).is_confirmed is False
    persisted = []
    reprocess = IngestionPipeline.reprocess

    def capture_mapping(pipeline, *args, **kwargs):
        staged = pipeline._db.execute(
            select(
                MetricMapping.unit_id,
                MetricMapping.unit_resolution,
                MetricMapping.unit_origin,
                MetricMapping.is_confirmed,
            ).where(MetricMapping.id == before.id)
        ).one()
        persisted.append(tuple(staged))
        return reprocess(pipeline, *args, **kwargs)

    monkeypatch.setattr(IngestionPipeline, "reprocess", capture_mapping)
    run_ingestion_worker()

    job = client.get(response.headers["Location"], headers=headers)
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "completed"
    assert persisted == [(None, "explicit_unresolved", None, True)]
    retained = mapping_for(run_id, header)
    assert (retained.unit_id, retained.unit_resolution, retained.unit_origin) == (
        None,
        "explicit_unresolved",
        None,
    )
    assert curated_codes(run_id) == {"ph"}


@pytest.mark.parametrize(
    ("header", "rejected_factor", "status", "code", "resolution", "origin"),
    [
        (
            "Air Flow SP [SL/min 20°C 1 atm]",
            None,
            422,
            "setpoint_needs_setpoint_metric",
            "resolved",
            "header",
        ),
        ("Air Flow [sL/min]", Fraction(5, 2), 404, "not_found", "explicit_unresolved", None),
    ],
    ids=["measured-setpoint", "invalid-catalog-uuid"],
)
def test_remap_refuses_a_measured_setpoint_or_a_rejected_catalog_uuid_before_queueing(
    gas_flow_ingest_env, client, header, rejected_factor, status, code, resolution, origin
):
    run_id = create_run("Refused airflow remap")
    source_id = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id
    )["data_source_id"]
    mapping = mapping_for(run_id, header)
    body = {
        "column_name": header,
        "measurement_type_code": "airflow_lpm",
        "reason": "Correct flow identity",
        "change_reason": "data_curation",
    }
    if rejected_factor is not None:
        with SessionLocal() as db:
            unit = db.scalars(select(Unit).where(Unit.symbol == "SL/min 20°C 1 atm")).one()
            unit.set_conversion_factor(rejected_factor)
            body["unit_id"] = str(unit.id)
            db.commit()
    before_counts = remap_command_counts(source_id)
    response = client.post(
        f"/api/curation/data-sources/{source_id}/columns/remap-metric",
        json=body,
        headers=keyed({"Authorization": gas_flow_ingest_env}),
    )

    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code
    assert remap_command_counts(source_id) == before_counts
    after = mapping_for(run_id, header)
    assert (after.id, after.measurement_type_id) == (mapping.id, mapping.measurement_type_id)
    assert (after.unit_id, after.unit_resolution, after.unit_origin, after.is_confirmed) == (
        mapping.unit_id,
        resolution,
        origin,
        False,
    )
    assert stored_unit_values(run_id, "airflow_lpm") == (set(), [])
