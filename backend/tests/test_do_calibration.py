"""Read calibrated oxygen transfer estimates through the scoped run API."""

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AuditLog
from tests.unit_resolution_support import (
    adopt_default_units,
    create_run,
    dry_gas_source,
    ingest_run_gas,
    keyed,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env

pytestmark = pytest.mark.integration


@pytest.mark.reference
@pytest.mark.parametrize(
    ("wet", "calibration_pressure", "head_pressure", "capacity", "kla"),
    [
        pytest.param(False, 1, 1.1, 39.3013, 186.9428, id="dry"),
        pytest.param(True, 1, 1.1, 39.3013, 186.9428, id="wet"),
        pytest.param(False, 1.5, 2.0, 30.1047, 93.4343, id="process-pressure"),
    ],
)
def test_do_calibration_enables_transfer_and_preserves_point_refusals(
    client, gas_flow_ingest_env, wet, calibration_pressure, head_pressure, capacity, kla
):
    run = create_run("Oxygen transfer")
    url = f"/api/runs/{run}"
    key = gas_flow_ingest_env
    headers = {"Authorization": key}
    adopt_default_units({"do": "%"})
    oxygen, carbon_dioxide, water = ("18.81", "1.045", "5") if wet else ("19.80", "1.10", "0")
    channels = ingest_run_gas(
        client,
        key,
        run,
        "Air Flow (mol/h)",
        "".join(
            f"{t / 100},5,{oxygen},{carbon_dioxide},20.95,2,1.242,{do},{water}\n"
            for t, do in enumerate((30, 30, 93, 93, 30, 30))
        ),
        ",DO (%),H2O (%)",
    )
    gas = dry_gas_source(channels)
    if wet:
        gas["outlet"].update(fraction_basis="wet", water=channels["h2o_percent"])
    source = client.put(
        f"{url}/gas-source",
        headers=keyed(headers),
        json={"gas": gas, "volume_l": 2},
    )
    assert source.status_code == 200, source.text

    def points():
        response = client.get(f"{url}/gas-series", headers=headers)
        assert response.status_code == 200, response.text
        return {
            item["metric"]: (item["unit"], [(p["value"], p["reason"]) for p in item["points"]])
            for item in response.json()["series"]
            if item["origin"] == "derived"
        }

    calibration = f"{url}/do-calibration"
    assert client.get(calibration, headers=headers).json() == {"calibration": None}
    missing = points()
    for metric in ("kla", "oxygen_transfer_capacity"):
        assert missing[metric][1] == [(None, "do_calibration_missing")] * 6

    declaration = {"temperature_c": 37, "pressure_atm": 1}
    command_headers = keyed(headers)
    first = client.put(calibration, headers=command_headers, json=declaration)
    assert first.status_code == 200, first.text
    replay = client.put(calibration, headers=command_headers, json=declaration)
    assert replay.headers["Command-Replayed"] == "true"
    default_calibration = {**declaration, "oxygen_fraction": 0.2095, "head_pressure_atm": None}
    assert client.get(calibration, headers=headers).json() == {"calibration": default_calibration}
    series = points()
    assert series["our"] == missing["our"]
    for metric, unit, value in (
        ("kla", "1/h", 216.1391),
        ("oxygen_transfer_capacity", "mmol/(L·h)", 45.4393),
    ):
        assert series[metric] == (
            unit,
            [
                (None, "do_interval_unavailable"),
                (pytest.approx(value, rel=0.0002), None),
                (None, "driving_fraction_below_threshold"),
                (None, "driving_fraction_below_threshold"),
                (None, "do_not_quasi_steady"),
                (pytest.approx(value, rel=0.0002), None),
            ],
        )

    pressurized_calibration = {
        **declaration,
        "pressure_atm": calibration_pressure,
        "head_pressure_atm": head_pressure,
    }
    pressurized = client.put(calibration, headers=keyed(headers), json=pressurized_calibration)
    assert pressurized.status_code == 200, pressurized.text
    assert int(pressurized.json()["result"]["data_revision"]) == (
        int(first.json()["result"]["data_revision"]) + 1
    )
    pressurized_points = points()
    assert pressurized_points["oxygen_transfer_capacity"][1][1] == (
        pytest.approx(capacity, abs=0.0001),
        None,
    )
    assert pressurized_points["kla"][1][1] == (pytest.approx(kla, abs=0.001), None)
    with SessionLocal() as db:
        updates = db.scalars(
            select(AuditLog)
            .where(AuditLog.target_type == "run", AuditLog.target_id == run)
            .order_by(AuditLog.id)
        )
        calibrations = [audit for audit in updates if "do_calibration" in (audit.after_json or {})]
        assert len(calibrations) == 2
        assert calibrations[1].before_json == {"do_calibration": default_calibration}
        assert calibrations[1].after_json == {
            "do_calibration": {**pressurized_calibration, "oxygen_fraction": 0.2095}
        }
        assert str(calibrations[1].receipt_id) == pressurized.json()["receipt_id"]
    for invalid_pressure in (
        {"pressure_atm": 2.01},
        {"head_pressure_atm": 0.49},
        {"head_pressure_atm": 2.01},
    ):
        out_of_range = client.put(
            calibration, headers=keyed(headers), json={**declaration, **invalid_pressure}
        )
        assert out_of_range.status_code == 200, out_of_range.text
        refused = points()
        for metric in ("kla", "oxygen_transfer_capacity"):
            assert refused[metric][1] == [(None, "do_calibration_out_of_range")] * 6
