"""Publish retained balances through response commands and the job worker."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    MeasurementType,
    SpeciesPart,
    SystemRecomputeState,
)
from app.services.balance.evaluator import BALANCE_METHODS
from tests.balance_response_fixtures import (
    _cell_consumption,
    _cells,
    _compute,
    _define,
    _fed_yield,
    _formation,
    _publish,
    _refresh,
    _review_metrics,
    _titer,
    balance_spec,
)
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.planning_fixtures import _binding_command
from tests.response_fixtures import claim_response
from tests.retained_balance_fixtures import _activate, _declare_probe, _online, _probe
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_system_recompute import _status

pytestmark = pytest.mark.integration


def test_mass_closure_converts_cumulative_gas_exchange_from_kilograms(jobs_lab):
    lab = jobs_lab
    codes = {"oxygen_uptake": "o2_uptake_total", "carbon_dioxide_release": "co2_release_total"}
    with Session(lab.fixture.engine) as db, db.begin():
        for code in codes.values():
            metric = db.get_one(MeasurementType, lab.metrics[code][0])
            metric.default_unit_id = lab.units["kg"]
            lab.metrics[code] = (metric.id, lab.units["kg"])
    _online(
        lab,
        "mass-ledger.csv",
        "0,2,0,0\n10,2.1,0.2,0.1\n",
        {
            "Vessel Volume (L)": ("vessel_volume", "L"),
            "Oxygen uptake (kg)": ("o2_uptake_total", "kg"),
            "Carbon dioxide release (kg)": ("co2_release_total", "kg"),
        },
    )
    inputs = {role: lab.metrics[code][0] for role, code in codes.items()}
    spec = balance_spec("mass_closure:v1", **inputs)
    for given in spec["inputs"].values():
        given["source_kind"] = "measurements"
    _declare_probe(
        lab,
        density={"form": "constant", "g_per_l": 1000, "source": "Pycnometer"},
        evaporation={"form": "constant", "g_per_h": 0, "source": "Closed vessel"},
    )
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    definitions = _define(lab, Closure=spec)
    _activate(lab)
    _compute(lab, definitions)

    result = _cells(lab, definitions)["Closure"]["scalar"]
    assert result["value"] == pytest.approx(1)
    mass = result["mass_closure"]
    assert mass["net_oxygen_uptake_g"] == pytest.approx(200)
    assert mass["net_carbon_dioxide_release_g"] == pytest.approx(100)


def test_rate_units_match_in_definitions_and_plan_options(jobs_lab):
    lab = jobs_lab
    biomass = lab.metrics["dry_cell_weight"][0]
    species = lab.metrics["ethanol_conc"][0]
    specific = balance_spec("specific_rate:v1", species=species, biomass=biomass)
    specific["calculation"]["parameters"]["direction"] = "formation"
    mean = specific | {"calculation": specific["calculation"] | {"method": "mean_specific_rate:v1"}}
    growth = balance_spec("growth_rate_on_amounts:v1", concentration=biomass)
    definitions = _define(lab, Specific=specific, Mean=mean, Growth=growth)

    plan = lab.client.get(lab.root + "/analysis-plan")
    assert plan.status_code == 200, plan.text
    options = {item["id"]: item["unit_symbol"] for item in plan.json()["response_options"]}
    for label, unit in (("Specific", "g/(g·h)"), ("Mean", "g/(g·h)"), ("Growth", "1/h")):
        definition = definitions[label]
        assert definition["active_spec"]["output_unit_symbol"] == unit
        assert options[definition["id"]] == unit


@pytest.mark.reference
def test_a_cell_rate_bounded_by_a_limit_in_mg_per_l_publishes_in_the_declared_unit(jobs_lab):
    lab = jobs_lab
    method, substrate, unit = "specific_rate:v1", "glucose", "pmol/cell/day"
    spec = _cell_consumption(
        lab, method, substrate, readings=((0, 5000), (24, 3000), (48, "<0.1")), unit="mg/L"
    )
    definitions = _define(lab, Rate=spec)
    assert definitions["Rate"]["active_spec"]["output_unit_symbol"] == unit
    _activate(lab, extra_source_units={substrate: [lab.units["mg/L"]]})
    _compute(lab, definitions)
    current = _cells(lab, definitions)["Rate"]
    assert current["freshness"] == "current"
    result = current["scalar"]
    assert (result["outcome"], result["unit"], result["value"]) == ("bounded", unit, None)
    assert (result["bounds"]["lower"], result["bounds"]["upper"]) == pytest.approx(
        (6.079255122, 6.079387282), abs=5e-7
    )
    (assay,) = result["bounds"]["assays"]
    assert assay["reporting_limit_g_per_l"] == pytest.approx(0.0001)
    assert result["display_value"] == 6.079


@pytest.mark.reference
def test_equal_reported_rate_bounds_keep_the_uncertain_reading_and_stay_out_of_means(jobs_lab):
    lab = jobs_lab
    spec = _cell_consumption(
        lab,
        "specific_rate:v1",
        "amino_acids",
        readings=((0, 3), (12, 2), (24, 1), (48, "<10")),
        end_hours=36,
    )
    binding = _binding_command(
        lab.client,
        lab.experiment,
        {"bindings": [{"run_id": str(lab.run), "unit": {"sample_role": "treatment"}}]},
    )
    assert binding.status_code == 200, binding.text
    definitions = _define(lab, Rate=spec)
    _activate(lab)
    _compute(lab, definitions)

    # The last reading affects the window sign but contributes nothing to the fitted slope.
    result = _cells(lab, definitions)["Rate"]["scalar"]
    assert (result["outcome"], result["value"]) == ("bounded", None)
    bounds = result["bounds"]
    assert bounds["lower"] == bounds["upper"] == pytest.approx(1321.1009174311926)
    (assay,) = bounds["assays"]
    assert (assay["time_hours"], assay["reporting_limit_g_per_l"]) == (48, 10)
    summary = lab.client.get(lab.root + "/summary")
    assert summary.status_code == 200, summary.text
    (response,) = summary.json()["responses"]
    assert response["exclusions"] == {"bounded": 1}
    assert response["overall"]["statistics"]["mean"] is None


def test_viable_cell_integrals_publish_with_reported_ivcd(jobs_lab):
    lab = jobs_lab
    _review_metrics(
        lab, viable_cell_density="cells/mL", ivcd="10^6 cell day/mL", product_concentration="g/L"
    )
    process = {
        0: "1,500000,0",
        24: "1,1000000,0.05",
        48: "1.05,2000000,0.15",
        72: "1.1,3000000,0.3",
    }
    reported_points = {12: 0.4, 36: 1.2, 60: 3.55, 84: 6.05}
    readings = "".join(
        f"{time},{process.get(time, ',,')},{reported_points.get(time, '')}\n"
        for time in sorted(process.keys() | reported_points.keys())
    )
    _online(
        lab,
        "viable-cells.csv",
        readings,
        {
            "Volume": ("vessel_volume", "L"),
            "Viable cells": ("viable_cell_density", "cells/mL"),
            "Product": ("product_concentration", "g/L"),
            "Imported IVCD": ("ivcd", "10^6 cell day/mL"),
        },
    )
    _declare_probe(lab)
    biomass = lab.metrics["viable_cell_density"][0]
    integrals = balance_spec("viable_cell_integrals:v1", biomass=biomass)
    integrals["selection"] = {"window": {"kind": "interval", "start_hours": 24, "end_hours": 72}}
    rate = balance_spec(
        "specific_rate:v1", biomass=biomass, species=lab.metrics["product_concentration"][0]
    )
    rate["calculation"]["parameters"]["direction"] = "formation"
    for spec in (integrals, rate):
        spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 24
        for given in spec["inputs"].values():
            given["source_kind"] = "measurements"
    definitions = _define(lab, Integrals=integrals, Productivity=rate)
    assert definitions["Productivity"]["active_spec"]["output_unit_symbol"] == "pg/cell/day"
    _activate(lab)
    _compute(lab, definitions)

    cells = _cells(lab, definitions)
    result = cells["Integrals"]["scalar"]
    assert result["value"] == pytest.approx(4.25e9)
    assert result["viable_cell_integrals"]["ivcd_cell_days_per_l"] == pytest.approx(4.0e9)
    reported = result["viable_cell_integrals"]["reported"]
    assert reported["value_cell_days_per_l"] == pytest.approx(4.0e9)
    assert (reported["reading_times_hours"], reported["time_hours"]) == ([12, 36, 60, 84], 84)
    assert cells["Productivity"]["scalar"]["value"] == pytest.approx(66.0688, abs=0.00005)
    assert cells["Productivity"]["scalar"]["unit"] == "pg/cell/day"


def test_admission_locates_each_missing_balance_approval(jobs_lab):
    lab = jobs_lab
    _probe(lab)
    definitions = _define(lab, Formation=_formation(lab, "lactate_conc"))
    for omitted, pointer, code in (
        ("lactate_conc", "/spec_version_ids/0/inputs/concentration", "metric_not_approved"),
        ("vessel_volume", "/run_ids/0/inputs/run.volume", "run_fact_metric_unapproved"),
    ):
        _activate(lab, unapproved=(omitted,))
        reply = _refresh(lab, definitions)
        assert reply.status_code == 409, reply.text
        assert reply.json()["detail"]["errors"] == [{"code": code, "pointer": pointer}]
    assert claim_response(lab.fixture.engine) is None


@pytest.fixture
def yielded(jobs_lab):
    lab = jobs_lab
    yield_spec = _fed_yield(lab)
    definitions = _define(
        lab,
        Formation=_formation(lab, "ethanol_conc"),
        Yield=yield_spec,
        Titer=_titer(lab, "ethanol_conc"),
    )
    _activate(lab)
    _compute(lab, definitions)
    return lab, definitions


def test_feed_composition_and_volume_approval_stale_only_the_balances_that_use_them(yielded):
    lab, definitions = yielded
    cells = _cells(lab, definitions)
    assert cells["Yield"]["scalar"]["value"] == pytest.approx(0.346218, abs=5e-7)
    assert cells["Yield"]["scalar"]["basis"] == "g/g"
    with Session(lab.fixture.engine) as db, db.begin():
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.alternative_names = ["unrelated pH alias"]
    assert all(cell["freshness"] == "current" for cell in _cells(lab, definitions).values())

    with Session(lab.fixture.engine) as db, db.begin():
        part = db.get_one(SpeciesPart, ("feed_sugar", "glucose"))
        part.gives_moles = 0.5
    changed = _cells(lab, definitions)
    assert changed["Yield"]["freshness_reasons"] == ["catalogue_changed"]
    assert changed["Titer"]["freshness"] == "current"

    _activate(lab, adopting=("vessel_volume",))
    adopted = _cells(lab, definitions)
    assert "plan_changed" in adopted["Yield"]["freshness_reasons"]
    assert "plan_changed" in adopted["Formation"]["freshness_reasons"]
    assert adopted["Titer"]["freshness"] == "current"


def _sweep(lab):
    from app.services.system_recompute import check_recompute

    with lab.fixture.engine.connect() as connection:
        check_recompute(connection, stopping=lambda: False)


def test_method_release_recomputes_only_its_cells_and_a_new_generation_shape_sweeps_again(
    yielded, monkeypatch
):
    lab, definitions = yielded
    _sweep(lab)
    before = _cells(lab, definitions)
    method = "net_formation:v1"
    original = BALANCE_METHODS[method]
    monkeypatch.setitem(
        BALANCE_METHODS,
        method,
        replace(original, version=original.version + 1),
    )
    cells = _cells(lab, definitions)
    assert cells["Formation"]["freshness_reasons"] == ["method_changed"]
    assert cells["Yield"]["freshness"] == cells["Titer"]["freshness"] == "current"
    _sweep(lab)
    assert _status(lab.client)["pending_cells"] == 1
    _publish(lab)
    _sweep(lab)
    assert _status(lab.client)["status"] == "settled"
    after = _cells(lab, definitions)
    assert after["Formation"]["freshness"] == "current"
    assert after["Formation"]["analysis_result_id"] != before["Formation"]["analysis_result_id"]
    assert after["Yield"] == before["Yield"]
    assert after["Titer"] == before["Titer"]
    assert claim_response(lab.fixture.engine) is None

    # A release that adds generation keys must sweep again even when nothing is stale.
    earlier = datetime(2026, 1, 1, tzinfo=UTC)
    with Session(lab.fixture.engine) as db, db.begin():
        state = db.get_one(SystemRecomputeState, 1)
        assert state.swept_generation is not None
        state.swept_generation = {
            key: value
            for key, value in state.swept_generation.items()
            if not key.startswith("balance_")
        }
        state.started_at = earlier
    assert _status(lab.client)["status"] == "settled"
    _sweep(lab)
    status = _status(lab.client)
    assert status["status"] == "settled" and status["pending_cells"] == 0
    with Session(lab.fixture.engine) as db:
        assert db.get_one(SystemRecomputeState, 1).started_at > earlier
    assert claim_response(lab.fixture.engine) is None
