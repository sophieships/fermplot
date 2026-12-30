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
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env

pytestmark = pytest.mark.integration


def test_fresh_airflow_withholds_rows_without_an_exact_measured_reference(
    gas_flow_ingest_env, client
):
    volumetric = ("sL/hr@20°C", "SL/min @ 20°C, 1 atm")
    with SessionLocal() as db:
        db.add_all(
            Unit(symbol=symbol, name=symbol, unit_type="volumetric_flow") for symbol in volumetric
        )
        db.commit()
    hourly = "Air Flow [sL/h]"
    stated = {
        "Airflow": None,
        "Air Flow [Nl/min]": "Nl/min",
        "Air Flow [SL/h 20°C]": "SL/h 20°C",
        hourly: "sL/h",
        **{f"Air Flow [{symbol}]": symbol for symbol in volumetric},
    }
    setpoints = {
        "Air Flow (setpoint) [SL/min 20°C 1 atm]": "setpoint",
        "Air Flow [SL/min 20°C 1 atm] SP": "SL/min 20°C 1 atm",
    }
    run_id = create_run("fresh airflow")
    columns = ",".join(f'"{header}"' for header in (*stated, *setpoints))
    csv = f"Time (h),{columns},pH\n0,{'1.0,' * len([*stated, *setpoints])}7.0\n"
    detail = ingest(client, gas_flow_ingest_env, "flow.csv", csv, run_id)

    assert detail["status"] == "completed"
    for header, symbol in stated.items():
        mapping = mapping_for(run_id, header)
        assert (mapping.unit_resolution, mapping.unit_id, mapping.unit_symbol_raw) == (
            "explicit_unresolved",
            None,
            symbol,
        )
    for header, symbol in setpoints.items():
        assert mapping_for(run_id, header).unit_symbol_raw == symbol
    assert curated_codes(run_id) == {"ph"}

    mappings = client.get(
        f"/api/runs/{run_id}/metric-mappings", headers=keyed({"Authorization": gas_flow_ingest_env})
    )
    assert mappings.status_code == 200, mappings.text
    rows = {row["original_column"]: row for row in mappings.json()["mappings"]}
    units = client.get("/api/units", headers={"Authorization": gas_flow_ingest_env})
    assert units.status_code == 200, units.text
    symbols = {unit["id"]: unit["symbol"] for unit in units.json()}
    offered = {symbols[unit_id] for unit_id in rows[hourly]["admissible_unit_ids"]}
    assert offered == {
        "mol/h",
        "NL/h 0°C 1 atm",
        "SL/h 20°C 1 atm",
        "SL/h 21.1°C 1 atm",
        "SL/h 25°C 1 atm",
        "SL/h 20°C 100 kPa",
    }
    assert rows["pH"]["admissible_unit_ids"] is None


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
