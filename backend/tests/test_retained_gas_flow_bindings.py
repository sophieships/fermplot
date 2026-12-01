"""Retained gas-flow bindings and mapping edits preserve the source and operator decisions."""

from fractions import Fraction

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementType, MetricMapping, Unit
from tests.unit_resolution_support import (
    choose_mapping_and_reprocess,
    create_run,
    curated_codes,
    ingest,
    keyed,
    mapping_for,
    normalized_rows,
    reprocess_ingestion,
    run_data_admission,
    stored_unit_values,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env
from tests.upload_fixtures import previewing as previewing

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("origin", ["header", "mapping"])
@pytest.mark.parametrize("metric_code", ["airflow_lpm", "custom_flow"])
def test_reprocess_rechecks_a_legacy_alias_and_keeps_an_operator_reference(
    gas_flow_ingest_env, client, origin, metric_code
):
    run_id = create_run("Retained hourly flow")
    header = "Air Flow [sL/hr]"
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH (pH)\n0,1.0,7.0\n", run_id
    )
    mapping = mapping_for(run_id, header)
    with SessionLocal() as db:
        retained = db.get_one(MetricMapping, mapping.id)
        if metric_code == "custom_flow":
            metric = MeasurementType(
                code="custom_flow",
                name="Custom flow",
                default_unit_id=db.scalar(select(Unit.id).where(Unit.symbol == "mol/h")),
            )
            db.add(metric)
            db.flush()
            retained.measurement_type_id = metric.id
        metric_id = retained.measurement_type_id
        unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "SL/h 20°C 1 atm"))
        retained.unit_id = unit_id
        retained.unit_origin = origin
        retained.unit_resolution = "resolved"
        retained.is_confirmed = True
        db.commit()

    reprocess_ingestion(client, gas_flow_ingest_env, detail["data_source_id"])

    retained = mapping_for(run_id, header)
    assert (retained.id, retained.measurement_type_id, retained.is_confirmed) == (
        mapping.id,
        metric_id,
        True,
    )
    admitted, _ = run_data_admission(client, gas_flow_ingest_env, run_id)
    if origin == "header":
        assert (retained.unit_id, retained.unit_resolution, retained.unit_origin) == (
            None,
            "explicit_unresolved",
            None,
        )
        assert curated_codes(run_id) == {"ph"}
        assert admitted == {"ph": [7.0]}
    else:
        assert (retained.unit_id, retained.unit_resolution, retained.unit_origin) == (
            unit_id,
            "resolved",
            "mapping",
        )
        assert stored_unit_values(run_id, metric_code) == (
            {"mol/h"},
            pytest.approx([144750000000 / 3481978166381], rel=1e-9, abs=0.0),
        )


def test_hourly_mapping_patch_refuses_a_minute_reference_and_keeps_an_hourly_reference(
    gas_flow_ingest_env, client
):
    run_id = create_run("Review hourly flow")
    header = "Air Flow [sL/h]"
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id
    )
    mapping = mapping_for(run_id, header)
    with SessionLocal() as db:
        minute_id = db.scalar(select(Unit.id).where(Unit.symbol == "SL/min 20°C 1 atm"))
        hour_id = db.scalar(select(Unit.id).where(Unit.symbol == "SL/h 20°C 1 atm"))
    path = f"/api/metric-mappings/{mapping.id}"
    headers = {"X-Api-Key": gas_flow_ingest_env}
    refused = client.patch(
        path, json={"unit_id": str(minute_id), "confirm": True}, headers=keyed(headers)
    )
    assert refused.status_code == 422, refused.text
    detail_code = refused.json()["detail"]
    assert detail_code["code"] == "gas_unit_contradicts_header"
    assert set(detail_code["accepted_units"]) == {
        "mol/h",
        "NL/h 0°C 1 atm",
        "SL/h 20°C 1 atm",
        "SL/h 21.1°C 1 atm",
        "SL/h 25°C 1 atm",
        "SL/h 20°C 100 kPa",
    }
    retained = mapping_for(run_id, header)
    assert (
        retained.unit_id,
        retained.unit_resolution,
        retained.unit_origin,
        retained.is_confirmed,
    ) == (None, "explicit_unresolved", None, False)

    accepted = client.patch(
        path, json={"unit_id": str(hour_id), "confirm": True}, headers=keyed(headers)
    )
    assert accepted.status_code == 200, accepted.text
    retained = mapping_for(run_id, header)
    assert (
        retained.unit_id,
        retained.unit_resolution,
        retained.unit_origin,
        retained.is_confirmed,
    ) == (hour_id, "resolved", "mapping", True)

    reprocess_ingestion(client, gas_flow_ingest_env, detail["data_source_id"])

    retained = mapping_for(run_id, header)
    assert (retained.unit_id, retained.unit_origin) == (hour_id, "mapping")
    assert stored_unit_values(run_id, "airflow_lpm") == (
        {"mol/h"},
        pytest.approx([144750000000 / 3481978166381], rel=1e-9, abs=0.0),
    )


@pytest.mark.parametrize(
    ("header", "unit_symbol", "rejected_factor", "code"),
    [
        ("Air Flow [sccm]", "SL/min 20°C 1 atm", None, "gas_unit_contradicts_header"),
        ("Air Flow [sL/min]", "SL/min 20°C 1 atm", Fraction(5, 2), "unit_not_found"),
        ("Air Flow [%]", "%", None, "gas_unit_not_molar_flow"),
    ],
    ids=["sccm", "invalid-catalog-uuid", "nonmolar"],
)
def test_mapping_patch_refuses_an_invalid_gas_unit(
    gas_flow_ingest_env, client, header, unit_symbol, rejected_factor, code
):
    run_id = create_run("Refused unit choice")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        f"Time (h),{header},pH (pH)\n0,1.0,7.0\n",
        run_id,
    )
    mapping = mapping_for(run_id, header)
    with SessionLocal() as db:
        reference = db.scalars(select(Unit).where(Unit.symbol == unit_symbol)).one()
        unit_id = reference.id
        if rejected_factor is not None:
            reference.set_conversion_factor(rejected_factor)
            db.commit()

    reply = client.patch(
        f"/api/metric-mappings/{mapping.id}",
        json={"unit_id": str(unit_id), "confirm": True},
        headers=keyed({"X-Api-Key": gas_flow_ingest_env}),
    )
    assert reply.status_code == 422, reply.text
    assert reply.json()["detail"]["code"] == code
    retained = mapping_for(run_id, header)
    assert (
        retained.unit_id,
        retained.unit_resolution,
        retained.unit_origin,
        retained.is_confirmed,
    ) == (None, "explicit_unresolved", None, False)
    assert curated_codes(run_id) == {"ph"}

    (original,) = normalized_rows(run_id, "pH (pH)")
    reprocess_ingestion(client, gas_flow_ingest_env, detail["data_source_id"])

    retained = mapping_for(run_id, header)
    assert (retained.unit_id, retained.unit_resolution, retained.unit_origin) == (
        None,
        "explicit_unresolved",
        None,
    )
    (replacement,) = normalized_rows(run_id, "pH (pH)")
    assert replacement.job_id != original.job_id
    assert curated_codes(run_id) == {"ph"}


@pytest.fixture
def legacy_setpoint(gas_flow_ingest_env, client):
    header = "Air Flow (setpoint)"
    run_id = create_run("legacy setpoint")
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH (pH)\n0,1.0,7.0\n", run_id
    )
    mapping_id = mapping_for(run_id, header).id
    with SessionLocal() as db:
        mapping = db.get_one(MetricMapping, mapping_id)
        mapping.measurement_type_id = db.scalar(
            select(MeasurementType.id).where(MeasurementType.code == "airflow_lpm")
        )
        mapping.unit_id = db.scalar(select(Unit.id).where(Unit.symbol == "SL/min 20°C 1 atm"))
        mapping.unit_origin = "mapping"
        mapping.unit_resolution = "resolved"
        mapping.is_confirmed = True
        db.commit()
    return run_id, detail["data_source_id"], mapping_id


def test_unit_only_patch_refuses_a_legacy_setpoint_and_reprocess_unbinds_it(
    gas_flow_ingest_env, client, legacy_setpoint
):
    run_id, source_id, mapping_id = legacy_setpoint
    header = "Air Flow (setpoint)"
    before = mapping_for(run_id, header)
    reply = client.patch(
        f"/api/metric-mappings/{mapping_id}",
        json={"unit_symbol": "NL/min 0°C 1 atm"},
        headers=keyed({"X-Api-Key": gas_flow_ingest_env}),
    )
    assert reply.status_code == 422, reply.text
    assert reply.json()["detail"]["code"] == "mapping_setpoint_requires_setpoint_metric"
    retained = mapping_for(run_id, header)
    assert (retained.measurement_type_id, retained.unit_id) == (
        before.measurement_type_id,
        before.unit_id,
    )
    assert (retained.unit_resolution, retained.unit_origin, retained.is_confirmed) == (
        "resolved",
        "mapping",
        True,
    )

    reprocess_ingestion(client, gas_flow_ingest_env, source_id)

    admitted, _ = run_data_admission(client, gas_flow_ingest_env, run_id)
    assert "airflow_lpm" not in admitted
    assert admitted["ph"] == [7.0]
    assert curated_codes(run_id) == {"ph"}
    retained = mapping_for(run_id, header)
    assert (retained.measurement_type_id, retained.is_confirmed) == (None, False)
    assert (retained.unit_id, retained.unit_resolution, retained.unit_origin) == (
        None,
        "explicit_unresolved",
        None,
    )


def test_setpoint_metric_repair_refuses_a_reference_for_unrecognized_unit_text(
    gas_flow_ingest_env, client, legacy_setpoint
):
    run_id, source_id, mapping_id = legacy_setpoint
    header = "Air Flow (setpoint)"
    reply = client.patch(
        f"/api/metric-mappings/{mapping_id}",
        json={"measurement_type_code": "airflow_setpoint", "unit_symbol": "NL/min 0°C 1 atm"},
        headers=keyed({"X-Api-Key": gas_flow_ingest_env}),
    )
    assert reply.status_code == 422, reply.text
    assert reply.json()["detail"]["code"] == "gas_unit_contradicts_header"
    assert "setpoint" in reply.json()["detail"]["message"]

    choose_mapping_and_reprocess(
        client,
        gas_flow_ingest_env,
        run_id,
        header,
        source_id,
        {"measurement_type_code": "airflow_setpoint", "unit_symbol": "mol/h"},
    )
    assert curated_codes(run_id) == {"airflow_setpoint", "ph"}
    assert stored_unit_values(run_id, "airflow_setpoint") == ({"mol/h"}, [1.0])


@pytest.mark.parametrize(
    ("header", "edit"),
    [
        ("Flow", {"measurement_type_code": "airflow_lpm"}),
        ("Airflow [Nl/min]", {"clear_unit": True}),
        ("pH", {"measurement_type_code": "airflow_lpm"}),
    ],
)
def test_a_mapping_edit_cannot_give_gas_flow_an_assumed_unit(
    gas_flow_ingest_env, client, header, edit
):
    run_id = create_run("flow mapping review")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        f"Time (h),{header},Glucose (g/L)\n0,1.0,2.0\n",
        run_id,
    )

    response = client.patch(
        f"/api/metric-mappings/{mapping_for(run_id, header).id}",
        json={**edit, "confirm": True},
        headers=keyed({"X-Api-Key": gas_flow_ingest_env}),
    )
    assert response.status_code == 200, response.text
    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, mapping.unit_id) == ("explicit_unresolved", None)

    reprocess_ingestion(client, gas_flow_ingest_env, detail["data_source_id"])

    (row,) = normalized_rows(run_id, header)
    assert (row.value_numeric, row.quality, row.unit_id) == (1.0, "suspect", None)
    assert not row.norm_metadata or "unit_assumption" not in row.norm_metadata
    assert curated_codes(run_id) == {"glucose"}


@pytest.mark.parametrize(
    ("review", "confirmed", "method"),
    [
        ({"confirm": True}, True, "exact"),
        ({"resolution_method": "manual"}, False, "manual"),
    ],
    ids=["confirmed", "manual"],
)
def test_reprocess_keeps_the_metric_and_requires_review_of_a_previously_inferred_flow_unit(
    gas_flow_ingest_env, client, review, confirmed, method
):
    with SessionLocal() as db:
        metric = db.scalars(
            select(MeasurementType).where(MeasurementType.code == "airflow_lpm")
        ).one()
        metric.quantity_kind = None
        db.commit()
    run_id = create_run("retained airflow review")
    detail = ingest(
        client,
        gas_flow_ingest_env,
        "flow.csv",
        "Time (h),Airflow,Glucose (g/L)\n0,1.0,2.0\n",
        run_id,
    )
    mapping = mapping_for(run_id, "Airflow")
    assert detail["status"] == "completed"
    assert mapping.unit_resolution == "absent_default"
    assert stored_unit_values(run_id, "airflow_lpm") == ({"mol/h"}, [1.0])
    response = client.patch(
        f"/api/metric-mappings/{mapping.id}",
        json=review,
        headers=keyed({"X-Api-Key": gas_flow_ingest_env}),
    )
    assert response.status_code == 200, response.text
    reviewed = mapping_for(run_id, "Airflow")
    assert (reviewed.unit_resolution, reviewed.unit_origin) == ("absent_default", "metric_default")
    assert (reviewed.is_confirmed, reviewed.resolution_method) == (
        confirmed,
        method,
    )
    with SessionLocal() as db:
        db.get_one(MeasurementType, mapping.measurement_type_id).quantity_kind = "inlet_gas_flow"
        db.commit()

    reprocess_ingestion(client, gas_flow_ingest_env, detail["data_source_id"])

    retained = mapping_for(run_id, "Airflow")
    assert retained.id == mapping.id
    assert retained.measurement_type_id == mapping.measurement_type_id
    assert (retained.is_confirmed, retained.resolution_method) == (confirmed, method)
    assert (retained.unit_resolution, retained.unit_id, retained.unit_origin) == (
        "explicit_unresolved",
        None,
        None,
    )
    (row,) = normalized_rows(run_id, "Airflow")
    assert (row.value_numeric, row.quality, row.unit_id) == (1.0, "suspect", None)
    assert curated_codes(run_id) == {"glucose"}

    choose_mapping_and_reprocess(
        client,
        gas_flow_ingest_env,
        run_id,
        "Airflow",
        detail["data_source_id"],
        {"unit_symbol": "NL/min 0°C 1 atm"},
    )
    reprocess_ingestion(client, gas_flow_ingest_env, detail["data_source_id"])

    assert mapping_for(run_id, "Airflow").unit_resolution == "resolved"
    assert stored_unit_values(run_id, "airflow_lpm") == (
        {"mol/h"},
        pytest.approx([2.676902], abs=1e-6),
    )
