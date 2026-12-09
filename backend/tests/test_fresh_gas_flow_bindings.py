"""Fresh uploads and mapping review use the gas-flow binding check."""

import pytest

from app.core.csv_processor import CSVProcessor
from app.db.database import SessionLocal
from app.models.domain import Unit
from tests.unit_resolution_support import (
    create_run,
    curated_codes,
    ingest,
    keyed,
    mapping_for,
    stored_unit_values,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("header", ["Air Flow [Nl/min]", "Air Flow [SL/h 20°C]", "Airflow"])
def test_fresh_airflow_withholds_rows_without_an_exact_reference(
    gas_flow_ingest_env, client, header
):
    run_id = create_run("fresh airflow")
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id
    )

    assert detail["status"] == "completed"
    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, mapping.unit_id) == ("explicit_unresolved", None)
    assert curated_codes(run_id) == {"ph"}


def test_fresh_airflow_converts_an_exact_reference(gas_flow_ingest_env, client):
    run_id = create_run("fresh airflow")
    header = "Air Flow [NL/min 0°C 1 atm]"
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id
    )

    assert detail["status"] == "completed"
    assert mapping_for(run_id, header).unit_resolution == "resolved"
    assert stored_unit_values(run_id, "airflow_lpm") == (
        {"mol/h"},
        pytest.approx([2.676902004377556], rel=1e-9),
    )


@pytest.mark.parametrize("symbol", ["sL/hr@20°C", "SL/min @ 20°C, 1 atm"])
def test_a_volumetric_catalog_symbol_does_not_supply_a_molar_flow_unit(
    gas_flow_ingest_env, client, symbol
):
    with SessionLocal() as db:
        db.add(Unit(symbol=symbol, name=symbol, unit_type="volumetric_flow"))
        db.commit()
    run_id = create_run("volumetric flow catalog")
    header = f"Air Flow [{symbol}]"
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f'Time (h),"{header}",pH\n0,1.0,7.0\n', run_id
    )

    assert detail["status"] == "completed"
    mapping = mapping_for(run_id, header)
    assert (mapping.unit_resolution, mapping.unit_id, mapping.unit_symbol_raw) == (
        "explicit_unresolved",
        None,
        symbol,
    )
    assert curated_codes(run_id) == {"ph"}


@pytest.mark.parametrize(
    ("header", "raw_unit"),
    [
        ("Air Flow (setpoint) [SL/min 20°C 1 atm]", "setpoint"),
        ("Air Flow [SL/min 20°C 1 atm] SP", "SL/min 20°C 1 atm"),
    ],
)
def test_fresh_setpoint_header_does_not_bind_measured_airflow(
    gas_flow_ingest_env, client, header, raw_unit
):
    run_id = create_run("fresh setpoint")
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id
    )

    assert detail["status"] == "completed"
    assert mapping_for(run_id, header).unit_symbol_raw == raw_unit
    assert curated_codes(run_id) == {"ph"}


def test_fresh_setpoint_binding_refuses_the_producers_measured_flow_match(
    gas_flow_ingest_env, client, monkeypatch
):
    run_id = create_run("fresh setpoint with measured flow match")
    header = "Air Flow [SL/min 20°C 1 atm] SP"
    resolve_variable = CSVProcessor.resolve_variable

    def proposed_metric(producer, column_name, resolve_header):
        if column_name == header:
            return "airflow_lpm", "resolved", None
        return resolve_variable(producer, column_name, resolve_header)

    monkeypatch.setattr(CSVProcessor, "resolve_variable", proposed_metric)
    detail = ingest(
        client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id
    )

    assert detail["status"] == "completed"
    mapping = mapping_for(run_id, header)
    assert (
        mapping.measurement_type_id,
        mapping.resolution_method,
        mapping.unit_id,
        mapping.unit_resolution,
        mapping.unit_symbol_raw,
    ) == (None, "unresolved", None, "explicit_unresolved", "SL/min 20°C 1 atm")
    assert curated_codes(run_id) == {"ph"}


def test_hourly_flow_review_offers_only_admissible_units(gas_flow_ingest_env, client):
    run_id = create_run("hourly flow review")
    header = "Air Flow [sL/h]"
    ingest(client, gas_flow_ingest_env, "flow.csv", f"Time (h),{header},pH\n0,1.0,7.0\n", run_id)

    mappings = client.get(
        f"/api/runs/{run_id}/metric-mappings", headers=keyed({"Authorization": gas_flow_ingest_env})
    )
    assert mappings.status_code == 200, mappings.text
    rows = {row["original_column"]: row for row in mappings.json()["mappings"]}
    units = client.get("/api/units", headers={"Authorization": gas_flow_ingest_env})
    assert units.status_code == 200, units.text
    symbols = {unit["id"]: unit["symbol"] for unit in units.json()}
    assert rows[header]["unit_resolution"] == "explicit_unresolved"
    offered = {symbols[unit_id] for unit_id in rows[header]["admissible_unit_ids"]}
    assert offered == {
        "mol/h",
        "NL/h 0°C 1 atm",
        "SL/h 20°C 1 atm",
        "SL/h 21.1°C 1 atm",
        "SL/h 25°C 1 atm",
        "SL/h 20°C 100 kPa",
    }
    assert rows["pH"]["admissible_unit_ids"] is None


def test_fresh_glucose_header_with_no_unit_adopts_its_default(gas_flow_ingest_env, client):
    run_id = create_run("fresh glucose")
    detail = ingest(client, gas_flow_ingest_env, "glucose.csv", "Time (h),Glucose\n0,1.0\n", run_id)

    assert detail["status"] == "completed"
    assert mapping_for(run_id, "Glucose").unit_resolution == "absent_default"
    assert stored_unit_values(run_id, "glucose") == ({"g/L"}, [1.0])
