"""Off-gas route conformance on curated readings and scoped commands."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.core.composition import FormulaKind, molar_mass, read_formula
from app.db.database import SessionLocal
from app.models.domain import (
    AuditLog,
    MeasurementChannel,
    MeasurementType,
    Run,
    RunGasSource,
    Workspace,
)
from app.schemas.balance_roles import MetricIdentity
from app.schemas.gas_specs import CompositionGas
from app.services.reactor_gas_record import GasTotals
from app.services.reactor_record import Series
from app.services.scientific_gas import gas_totals
from tests.contract_conformance._harness import check_case, registered, schema
from tests.unit_resolution_support import (
    adopt_default_units,
    authorize_ingest_api_key,
    create_run,
    ingest,
    keyed,
)
from tests.unit_resolution_support import gas_flow_ingest_env as gas_flow_ingest_env

pytestmark = pytest.mark.integration
SERIES = "/api/runs/{run_id}/gas-series"
SOURCE = "/api/runs/{run_id}/gas-source"


def _url(path, run):
    return path.format(run_id=run)


def _run_channels(run):
    with SessionLocal() as db:
        rows = db.execute(
            select(MeasurementType.code, MeasurementChannel.acquisition_id, MeasurementType.id)
            .join(MeasurementType, MeasurementChannel.measurement_type_id == MeasurementType.id)
            .where(MeasurementChannel.run_id == UUID(run))
            .distinct()
        )
        return {
            code: {
                "metric_id": str(metric_id),
                "source_kind": "measurements",
                "assay_method": None,
                "acquisition_selection": {
                    "policy": "explicit_per_run:v1",
                    "bindings": [{"run_id": run, "acquisition_id": str(acquisition_id)}],
                },
            }
            for code, acquisition_id, metric_id in rows
        }


def _ingest_gas(client, key, run, flow_header, rows, extra_header=""):
    adopt_default_units(
        {
            "o2_percent": "%",
            "co2_percent": "%",
            "inlet_o2_percent": "%",
            "vessel_volume": "L",
            "h2o_percent": "%",
            "o2_flow": "mol/h",
            "off_gas_flow": "mol/h",
        }
    )
    job = ingest(
        client,
        key,
        "off-gas.csv",
        f"Time (h),{flow_header},O2 (%),CO2 (%),Inlet O2 (%),Vessel Volume (L),rq (mol/mol){extra_header}\n"
        + rows,
        run,
    )
    assert job["status"] == "completed", job
    return _run_channels(run)


def _dry_source(channels):
    return {
        "form": "composition",
        "lines": {
            "air": {
                "flow": channels["airflow_lpm"],
                "flow_basis": "dry",
                "fraction_basis": "dry",
                "oxygen": {"constant": 0.2095},
                "carbon_dioxide": {"constant": 0.0004},
                "inert": None,
                "water": None,
            },
        },
        "outlet": {
            "fraction_basis": "dry",
            "oxygen": channels["o2_percent"],
            "carbon_dioxide": channels["co2_percent"],
            "flow": None,
            "inert": None,
            "water": None,
        },
    }


@pytest.fixture
def gas_run(client, gas_flow_ingest_env):
    key = gas_flow_ingest_env
    run = create_run("Off-gas rates")
    channels = _ingest_gas(
        client,
        key,
        run,
        "Air Flow (mol/h)",
        "0,5,19.80,1.10,20.95,2,1.242\n1,5,19.80,1.10,20.95,3,0.95\n",
    )
    body = {"gas": _dry_source(channels), "volume_l": 2}
    return run, {"X-Api-Key": key}, body, channels


@pytest.mark.parametrize(
    "operation", [registered(schema[SOURCE]["put"]), registered(schema[SERIES]["get"])]
)
def test_pin_gas_route(operation, client, gas_run):
    run, headers, body, _ = gas_run
    path_parameters = {"run_id": run}
    if operation.method == "put":
        response = check_case(
            operation.Case(
                path_parameters=path_parameters,
                headers=keyed(headers),
                body=body,
                media_type="application/json",
            ),
            client,
        )
        assert response.status_code == 200, response.text
        assert response.json()["result"]["id"] == run
    else:
        missing = check_case(
            operation.Case(path_parameters=path_parameters, headers=headers), client
        )
        assert missing.status_code == 422
        assert missing.json()["detail"] == {
            "code": "gas_source_missing",
            "message": "This run is missing a gas source declaration.",
        }
        put = client.put(_url(SOURCE, run), headers=keyed(headers), json=body)
        assert put.status_code == 200, put.text
        response = check_case(
            operation.Case(path_parameters=path_parameters, headers=headers), client
        )
        assert response.status_code == 200, response.text
        series = {(item["origin"], item["metric"]): item for item in response.json()["series"]}
        assert [p["time_hours"] for p in series["derived", "rq"]["points"]] == [0, 1]
        assert series["derived", "rq"]["points"][0]["value"] == pytest.approx(0.9029618, abs=1e-7)
        assert series["derived", "our"]["points"][0]["value"] == pytest.approx(29.3132, abs=1e-4)
        assert series["reported", "rq"]["acquisition_id"] is not None
        assert [(p["value"], p["flag"]) for p in series["reported", "rq"]["points"]] == [
            (1.242, "consistent with a mass basis"),
            (0.95, None),
        ]


def test_source_correction_and_replay_record_only_changes(client, gas_run):
    run, headers, body, channels = gas_run
    path = _url(SOURCE, run)
    command_headers = keyed(headers)
    first = client.put(path, headers=command_headers, json=body)
    replay = client.put(path, headers=command_headers, json=body)
    same = client.put(path, headers=keyed(headers), json=body)
    corrected_gas = _dry_source(channels)
    corrected_gas["lines"]["air"]["oxygen"] = channels["inlet_o2_percent"]
    correction = {"gas": corrected_gas, "volume_l": None}
    updated = client.put(path, headers=keyed(headers), json=correction)
    volume = client.put(
        f"/api/runs/{run}/volume-source",
        headers=keyed(headers),
        json={"source": "controller", "metric_id": channels["vessel_volume"]["metric_id"]},
    )
    for response in (first, replay, same, updated, volume):
        assert response.status_code == 200, response.text
    revision = int(first.json()["result"]["data_revision"])
    assert replay.headers["Command-Replayed"] == "true"
    assert int(same.json()["result"]["data_revision"]) == revision
    assert int(updated.json()["result"]["data_revision"]) == revision + 1
    with SessionLocal() as db:
        audits = db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "run_gas_source",
                AuditLog.target_id == run,
            )
            .order_by(AuditLog.id)
        ).all()
        assert [(row.action, row.before_json, row.after_json) for row in audits] == [
            ("create", None, body),
            ("update", body, correction),
        ]
    read = client.get(_url(SERIES, run), headers=headers)
    assert read.status_code == 200, read.text
    rates = next(item for item in read.json()["series"] if item["metric"] == "our")
    assert [point["value"] for point in rates["points"]] == pytest.approx(
        [29.3132, 19.5421],
        abs=1e-4,
    )


@pytest.mark.parametrize("operation", [registered(schema[SOURCE]["get"])])
def test_pin_gas_source_read(operation, client, gas_run):
    run, headers, body, _ = gas_run
    undeclared = check_case(
        operation.Case(path_parameters={"run_id": run}, headers=headers), client
    )
    assert undeclared.status_code == 422, undeclared.text
    assert undeclared.json() == {
        "detail": {
            "code": "gas_source_missing",
            "message": "This run is missing a gas source declaration.",
        }
    }
    put = client.put(_url(SOURCE, run), headers=keyed(headers), json=body)
    assert put.status_code == 200, put.text
    declared = check_case(operation.Case(path_parameters={"run_id": run}, headers=headers), client)
    assert declared.status_code == 200, declared.text
    assert declared.json()["gas"]["lines"]["air"]["oxygen"] == {"constant": 0.2095}
    missing = check_case(
        operation.Case(path_parameters={"run_id": str(uuid4())}, headers=headers), client
    )
    assert missing.status_code == 404, missing.text
    assert missing.json() == {"detail": {"code": "not_found"}}


def test_viewer_reads_declaration_after_channel_removal(client, gas_run, monkeypatch):
    run, headers, body, channels = gas_run
    put = client.put(_url(SOURCE, run), headers=keyed(headers), json=body)
    assert put.status_code == 200, put.text
    with SessionLocal() as db:
        db.execute(
            delete(MeasurementChannel).where(
                MeasurementChannel.run_id == UUID(run),
                MeasurementChannel.measurement_type_id == UUID(channels["o2_percent"]["metric_id"]),
            )
        )
        stored = db.get_one(RunGasSource, UUID(run)).declaration
        db.commit()
    authorize_ingest_api_key(monkeypatch, "gas-viewer", role="viewer")
    viewer = {"X-Api-Key": "gas-viewer"}
    source = client.get(_url(SOURCE, run), headers=viewer)
    assert source.status_code == 200, source.text
    assert source.json() == stored
    series = client.get(_url(SERIES, run), headers=viewer)
    assert series.status_code == 422, series.text
    assert series.json() == {
        "detail": {
            "code": "gas_source_invalid",
            "field": "gas.outlet.oxygen",
            "message": "Expected one eligible acquisition with compatible units and distinct times.",
        }
    }


def test_source_routes_are_scoped_to_the_run_and_its_channels(client, gas_run, monkeypatch):
    run, headers, body, _ = gas_run
    other = create_run("Unrelated run")
    wrong_channel = client.put(_url(SOURCE, other), headers=keyed(headers), json=body)
    assert wrong_channel.status_code == 422
    assert wrong_channel.json()["detail"]["field"] == "gas.lines.air.flow"
    with SessionLocal() as db:
        visible = db.get_one(Run, UUID(other))
        other_workspace = db.scalar(
            select(Workspace.id).where(Workspace.id != visible.workspace_id).limit(1)
        )
        hidden_run = Run(name="Hidden run", workspace_id=other_workspace)
        db.add(hidden_run)
        db.flush()
        hidden_id = str(hidden_run.id)
        db.commit()
    hidden = client.put(_url(SOURCE, hidden_id), headers=keyed(headers), json=body)
    assert hidden.status_code == 404, hidden.text
    assert hidden.json()["detail"] == {"code": "not_found"}
    hidden_read = client.get(_url(SOURCE, hidden_id), headers=headers)
    assert hidden_read.status_code == 404, hidden_read.text
    assert hidden_read.json() == {"detail": {"code": "not_found"}}
    authorize_ingest_api_key(monkeypatch, "gas-viewer", role="viewer")
    viewer = client.put(_url(SOURCE, run), headers=keyed({"X-Api-Key": "gas-viewer"}), json=body)
    assert viewer.status_code == 403, viewer.text


def test_registered_volumetric_flow_is_converted_to_molar(client, gas_flow_ingest_env):
    run = create_run("Volumetric gas flow")
    key = gas_flow_ingest_env
    channels = _ingest_gas(
        client, key, run, "Air Flow (NL/h 0°C 1 atm)", "0,112.069848,19.80,1.10,20.95,2,1.242\n"
    )
    headers = {"X-Api-Key": key}
    put = client.put(
        _url(SOURCE, run),
        headers=keyed(headers),
        json={"gas": _dry_source(channels)},
    )
    assert put.status_code == 200, put.text
    result = client.get(_url(SERIES, run), headers=headers)
    assert result.status_code == 200, result.text
    by_metric = {item["metric"]: item for item in result.json()["series"]}
    assert by_metric["vessel_our"]["points"][0]["value"] == pytest.approx(0.0586264, abs=1e-7)
    assert "our" not in by_metric


def test_gas_series_derives_per_liter_rates_from_kilograms_and_density(client, gas_flow_ingest_env):
    key = gas_flow_ingest_env
    run = create_run("Scale volume for gas exchange")
    adopt_default_units({"vessel_weight": "kg"})
    channels = _ingest_gas(
        client,
        key,
        run,
        "Air Flow (mol/h)",
        "0,1,20,10,30,2,1,2\n1,1,20,10,30,4,1,4\n",
        ",Vessel Weight (kg)",
    )
    headers = {"X-Api-Key": key}
    volume = client.put(
        f"/api/runs/{run}/volume-source",
        headers=keyed(headers),
        json={
            "source": "weight_over_density",
            "metric_id": channels["vessel_weight"]["metric_id"],
            "broth_mass_tared": True,
            "density": {"form": "constant", "g_per_l": 1000, "source": "Pycnometer"},
        },
    )
    assert volume.status_code == 200, volume.text
    gas = _dry_source(channels)
    gas["lines"]["air"].update(oxygen={"constant": 0.3}, carbon_dioxide={"constant": 0})
    declared = client.put(_url(SOURCE, run), headers=keyed(headers), json={"gas": gas})
    assert declared.status_code == 200, declared.text

    result = client.get(_url(SERIES, run), headers=headers)

    assert result.status_code == 200, result.text
    rates = {item["metric"]: item["points"] for item in result.json()["series"]}
    assert [point["value"] for point in rates["our"]] == pytest.approx([50, 25])
    assert [point["value"] for point in rates["cer"]] == pytest.approx([50, 25])


@pytest.mark.parametrize("configuration", ["wet_outlet", "two_lines"])
def test_gas_series_agrees_with_closure_composition(client, gas_flow_ingest_env, configuration):
    key = gas_flow_ingest_env
    run = create_run("Composition gas")
    extra_header, extra_value = (
        (",H2O (%)", "3") if configuration == "wet_outlet" else (",O2 Flow (mol/h)", "1")
    )
    channels = _ingest_gas(
        client,
        key,
        run,
        "Air Flow (mol/h)",
        f"0,5,19.80,1.10,20.95,2,1.242,{extra_value}\n1,5,19.80,1.10,20.95,2,1.242,{extra_value}\n",
        extra_header,
    )
    gas = _dry_source(channels)
    values = {
        "gas.lines.air.flow": 5,
        "gas.outlet.oxygen": 0.198,
        "gas.outlet.carbon_dioxide": 0.011,
    }
    if configuration == "wet_outlet":
        gas["outlet"].update(fraction_basis="wet", water=channels["h2o_percent"])
        values["gas.outlet.water"] = 0.03
    else:
        gas["lines"]["enrichment"] = {
            **gas["lines"]["air"],
            "flow": channels["o2_flow"],
            "oxygen": {"constant": 1},
            "carbon_dioxide": {"constant": 0},
        }
        values["gas.lines.enrichment.flow"] = 1
    headers = {"X-Api-Key": key}
    put = client.put(_url(SOURCE, run), headers=keyed(headers), json={"gas": gas})
    assert put.status_code == 200, put.text
    read = client.get(_url(SERIES, run), headers=headers)
    assert read.status_code == 200, read.text

    identities = {
        UUID(gas_line["flow"]["metric_id"]): MetricIdentity("inlet_gas_flow", None)
        for gas_line in gas["lines"].values()
    }
    closure = gas_totals(
        CompositionGas.model_validate(gas),
        {path: Series([0, 1], [value, value]) for path, value in values.items()},
        identities,
        max_bracket_gap_hours=1,
        assay_times=[0, 1],
    )
    assert isinstance(closure, GasTotals)
    derived = {
        item["metric"]: item["points"][0]["value"]
        for item in read.json()["series"]
        if item["origin"] == "derived"
    }
    assert (derived["vessel_our"], derived["vessel_cer"]) == pytest.approx(
        (
            closure.net_oxygen_uptake_g.values[-1]
            / molar_mass(read_formula("O2", FormulaKind.MOLECULAR)),
            closure.net_carbon_dioxide_release_g.values[-1]
            / molar_mass(read_formula("CO2", FormulaKind.MOLECULAR)),
        )
    )


def test_measured_outlet_uses_its_flow_and_converts_fractions(client, gas_flow_ingest_env):
    key = gas_flow_ingest_env
    run = create_run("Measured outlet flow")
    channels = _ingest_gas(
        client,
        key,
        run,
        "Air Flow (mol/h)",
        "0,5,18.819,1.1,20.95,2,1,10,4\n1,5,18.819,1.1,20.95,2,1,100,4\n",
        ",H2O (%),Off-gas flow (mol/h)",
    )
    gas = _dry_source(channels)
    gas["outlet"].update(
        fraction_basis="wet",
        water=channels["h2o_percent"],
        flow={"flow": channels["off_gas_flow"], "basis": "dry"},
    )
    headers = {"X-Api-Key": key}
    put = client.put(_url(SOURCE, run), headers=keyed(headers), json={"gas": gas})
    assert put.status_code == 200, put.text
    read = client.get(_url(SERIES, run), headers=headers)
    assert read.status_code == 200, read.text
    series = {
        item["metric"]: item["points"]
        for item in read.json()["series"]
        if item["origin"] == "derived"
    }
    points = {metric: readings[0] for metric, readings in series.items()}
    assert (series["vessel_our"][1]["value"], series["vessel_our"][1]["reason"]) == (
        None,
        "out_of_range",
    )
    assert (points["vessel_our"]["value"], points["vessel_cer"]["value"]) == pytest.approx(
        (0.2111, 0.0468888889)
    )
    assert (points["rq"]["value"], points["rq"]["reason"]) == (
        None,
        "oxygen_drop_below_threshold",
    )
