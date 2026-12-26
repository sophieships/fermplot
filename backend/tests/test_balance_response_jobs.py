"""Publish retained balances through response commands and the job worker."""

from copy import copy
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import (
    AnalysisResult,
    MeasurementType,
    Run,
    SpeciesPart,
    SystemRecomputeState,
)
from app.services.balance.evaluator import BALANCE_METHODS
from tests.balance_response_fixtures import (
    _addition,
    _amount_growth,
    _assays,
    _cell_consumption,
    _cells,
    _compute,
    _define,
    _fed_yield,
    _feed,
    _formation,
    _formation_spec,
    _inoculate,
    _measured_formation,
    _publish,
    _refresh,
    _review_metrics,
    _scale,
    _scale_formation,
    _titer,
    _write,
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


def test_measured_formation_publishes_choices_and_an_addition_stales_it(jobs_lab):
    lab = jobs_lab
    definitions = _define(lab, Formation=_measured_formation(lab))
    feed = _feed(lab)
    _activate(lab)
    _compute(lab, definitions)
    cell = _cells(lab, definitions)["Formation"]
    assert cell["freshness"] == "current"
    result = cell["scalar"]
    assert result["value"] == pytest.approx(7.400)
    assert (result["unit"], result["volume_source"], result["withdrawal_source"]) == (
        "g",
        "measured",
        "samples",
    )
    response = definitions["Formation"]["id"]
    reply = lab.client.get(
        lab.root + f"/responses/{response}/history", params={"run_id": str(lab.run)}
    )
    assert reply.status_code == 200, reply.text
    [entry] = reply.json()["entries"]
    choices = {item["key"]: item for item in entry["science"]["choices"]}
    assert choices["response_method"]["value"] == "net_formation:v1"
    assert choices["response_method"]["origin"]["kind"] == "person"
    assert choices["sample_order"]["origin"]["kind"] == "default"
    for nested in ("inputs", "units"):
        assert entry["science"][nested]

    _addition(lab, feed, 0.01)
    stale = _cells(lab, definitions)["Formation"]
    assert stale["freshness_reasons"] == ["run_changed"]
    assert stale["run_data_revision"] == cell["run_data_revision"]
    current = lab.client.get(lab.url)
    assert int(current.json()["data_revision"]) > int(cell["run_data_revision"])


def test_scale_and_undeclared_runs_publish_different_outcomes_in_one_batch(jobs_lab):
    lab = jobs_lab
    formation = _scale_formation(lab)
    other = copy(lab)
    with Session(lab.fixture.engine) as db, db.begin():
        run = db.get_one(Run, lab.run)
        other.run = uuid4()
        db.add(
            Run(
                id=other.run,
                workspace_id=run.workspace_id,
                experiment_id=run.experiment_id,
                name="Undeclared volume",
                status="completed",
                origin_kind=run.origin_kind,
                origin_ts_utc=run.origin_ts_utc,
            )
        )
    other.url = f"/api/runs/{other.run}"
    _assays(other, "S0,0,1\nS10,10,5\n", "ethanol_conc")
    _inoculate(other)
    definitions = _define(lab, Formation=formation)
    _activate(lab)
    _compute(lab, definitions, lab.run, other.run)
    scale = _cells(lab, definitions)["Formation"]["scalar"]
    assert scale["value"] == pytest.approx(6.400)
    assert scale["volume_source"] == "weight_over_density"
    undeclared = _cells(lab, definitions, other.run)["Formation"]
    assert undeclared["freshness"] == "current"
    assert undeclared["scalar"]["reason"] == "no_volume_channel"
    assert undeclared["scalar"]["value"] is None


def test_growth_uses_sample_corrected_amounts(jobs_lab):
    lab = jobs_lab
    definitions = _define(lab, Growth=_amount_growth(lab))
    _activate(lab)
    _compute(lab, definitions)
    result = _cells(lab, definitions)["Growth"]["scalar"]
    assert result["value"] == pytest.approx(0.346574, abs=5e-7)
    assert (result["unit"], result["withdrawal_source"]) == ("1/h", "samples")


def test_mass_closure_publishes_a_value_from_the_declared_volume(jobs_lab):
    lab = jobs_lab
    _probe(lab, readings="0,2\n10,2.1\n")
    _declare_probe(lab, density={"form": "constant", "g_per_l": 1000, "source": "Pycnometer"})
    feed = _write(lab, "POST", "/solutions", 201, name="Feed", lines=[])["id"]
    for time, amount, kind in [
        (0, 200, "initial_charge"),
        (5, 100, "addition"),
        (10, 50, "addition"),
    ]:
        _write(
            lab,
            "POST",
            f"/solutions/{feed}/additions",
            201,
            time_hours=time,
            amount=amount,
            unit="g",
            kind=kind,
        )
    spec = balance_spec("mass_closure:v1")
    spec["absent_gases"] = ["oxygen", "carbon_dioxide"]
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    definitions = _define(lab, Closure=spec)
    _activate(lab)
    _compute(lab, definitions)

    result = _cells(lab, definitions)["Closure"]["scalar"]
    assert (result["outcome"], result["volume_source"]) == ("value", "measured")
    assert result["value"] == pytest.approx(1)
    assert result["mass_closure"]["delivered_g"] == {"solutions.Feed": 100}
    assert result["mass_closure"]["start_mass_g"] == pytest.approx(2000)


def test_mass_closure_stores_missing_broth_density(jobs_lab):
    lab = jobs_lab
    _probe(lab)
    definitions = _define(lab, Closure=balance_spec("mass_closure:v1"))
    _activate(lab)
    (job,) = _compute(lab, definitions)
    with Session(lab.fixture.engine) as db:
        result = db.get_one(
            AnalysisResult, UUID(job["result"]["analysis_result_id"])
        ).scalar_outputs
    assert result is not None
    assert (result["outcome"], result["reason"], result["role"]) == (
        "missing",
        "broth_density_missing",
        "run.volume",
    )
    assert _cells(lab, definitions)["Closure"]["scalar"]["reason"] == "broth_density_missing"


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
    _declare_probe(lab, density={"form": "constant", "g_per_l": 1000, "source": "Pycnometer"})
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    definitions = _define(lab, Closure=spec)
    _activate(lab)
    _compute(lab, definitions)

    result = _cells(lab, definitions)["Closure"]["scalar"]
    assert result["value"] == pytest.approx(1)
    mass = result["mass_closure"]
    assert mass["net_oxygen_uptake_g"] == pytest.approx(200)
    assert mass["net_carbon_dioxide_release_g"] == pytest.approx(100)


def test_rate_units_match_in_definitions_plan_options_and_published_cells(jobs_lab):
    lab = jobs_lab
    _probe(lab, readings="0,2\n2,2\n4,2\n6,2\n")
    _assays(lab, "S0,0,1,1\nS2,2,3,2\nS4,4,5,4\nS6,6,7,8\n", "ethanol_conc", "dry_cell_weight")
    biomass = lab.metrics["dry_cell_weight"][0]
    species = lab.metrics["ethanol_conc"][0]
    specific = balance_spec("specific_rate:v1", species=species, biomass=biomass)
    specific["calculation"]["parameters"].update(direction="formation", max_bracket_gap_hours=2)
    mean = specific | {"calculation": specific["calculation"] | {"method": "mean_specific_rate:v1"}}
    growth = balance_spec("growth_rate_on_amounts:v1", concentration=biomass)
    growth["calculation"]["parameters"]["max_bracket_gap_hours"] = 2
    definitions = _define(lab, Specific=specific, Mean=mean, Growth=growth)
    _activate(lab)
    _compute(lab, definitions)

    plan = lab.client.get(lab.root + "/analysis-plan")
    assert plan.status_code == 200, plan.text
    options = {item["id"]: item["unit_symbol"] for item in plan.json()["response_options"]}
    cells = _cells(lab, definitions)
    for label, unit in (("Specific", "g/(g·h)"), ("Mean", "g/(g·h)"), ("Growth", "1/h")):
        definition = definitions[label]
        assert definition["active_spec"]["output_unit_symbol"] == unit
        assert options[definition["id"]] == unit
        assert cells[label]["freshness"] == "current"
        assert (cells[label]["scalar"]["outcome"], cells[label]["scalar"]["unit"]) == (
            "value",
            unit,
        )


@pytest.mark.reference
@pytest.mark.parametrize(
    ("method", "substrate", "unit", "bounds", "display"),
    [
        ("specific_rate:v1", "glucose", "pmol/cell/day", (6.079255122, 6.079387282), 6.079),
        ("mean_specific_rate:v1", "amino_acids", "pg/cell/day", (1111.088889, 1111.111111), 1111),
    ],
)
def test_version_four_cell_rates_refresh_in_the_declared_unit(
    jobs_lab, monkeypatch, method, substrate, unit, bounds, display
):
    lab = jobs_lab
    spec = _cell_consumption(
        lab, method, substrate, readings=((0, 5000), (24, 3000), (48, "<0.1")), unit="mg/L"
    )
    definitions = _define(lab, Rate=spec)
    assert definitions["Rate"]["active_spec"]["output_unit_symbol"] == unit
    _activate(lab, extra_source_units={substrate: [lab.units["mg/L"]]})
    with monkeypatch.context() as prior:
        prior.setitem(BALANCE_METHODS, method, replace(BALANCE_METHODS[method], version=4))
        _compute(lab, definitions)
        previous = _cells(lab, definitions)["Rate"]
        assert previous["freshness"] == "current"

    stale = _cells(lab, definitions)["Rate"]
    assert stale["freshness_reasons"] == ["method_changed"]
    assert stale["analysis_result_id"] == previous["analysis_result_id"]
    _compute(lab, definitions)
    current = _cells(lab, definitions)["Rate"]
    assert current["freshness"] == "current"
    assert current["analysis_result_id"] != previous["analysis_result_id"]
    result = current["scalar"]
    assert (result["outcome"], result["unit"], result["value"]) == ("bounded", unit, None)
    assert (result["bounds"]["lower"], result["bounds"]["upper"]) == pytest.approx(bounds, abs=5e-7)
    (assay,) = result["bounds"]["assays"]
    assert assay["reporting_limit_g_per_l"] == pytest.approx(0.0001)
    assert result["display_value"] == display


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


@pytest.mark.parametrize(
    ("window", "reported_points", "ivcc", "ivcd", "reported_ivcd", "reading_times"),
    [
        (None, {0: 0, 24: 0.8, 48: 2.3, 72: 4.8}, 5.0e9, 4.75e9, 4.8e9, [0, 72]),
        ((24, 72), {0: 0, 24: 0.8, 48: 2.3, 72: 4.8}, 4.25e9, 4.0e9, 4.0e9, [24, 72]),
        (
            (24, 72),
            {12: 0.4, 36: 1.2, 60: 3.55, 84: 6.05},
            4.25e9,
            4.0e9,
            4.0e9,
            [12, 36, 60, 84],
        ),
        ((24, 72), {0: 0, 24: 0.8, 48: 2.3}, 4.25e9, 4.0e9, None, []),
    ],
    ids=["whole-run", "exact-bounds", "interpolated-bounds", "unbracketed-end"],
)
def test_viable_cell_integrals_publish_with_reported_ivcd(
    jobs_lab, window, reported_points, ivcc, ivcd, reported_ivcd, reading_times
):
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
    if window is not None:
        start, end = window
        integrals["selection"] = {
            "window": {"kind": "interval", "start_hours": start, "end_hours": end}
        }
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
    assert result["value"] == pytest.approx(ivcc)
    assert result["viable_cell_integrals"]["ivcd_cell_days_per_l"] == pytest.approx(ivcd)
    reported = result["viable_cell_integrals"]["reported"]
    if reported_ivcd is None:
        assert reported is None
    else:
        assert reported["value_cell_days_per_l"] == pytest.approx(reported_ivcd)
        assert reported["reading_times_hours"] == reading_times
        assert reported["time_hours"] == reading_times[-1]
    assert cells["Productivity"]["scalar"]["value"] == pytest.approx(66.0688, abs=0.00005)
    assert cells["Productivity"]["scalar"]["unit"] == "pg/cell/day"


def test_overlapping_weight_acquisitions_withhold_closure_and_keep_v1_titer(jobs_lab):
    lab = jobs_lab
    for name, readings in (("scale-a", "0,2060\n5,2100\n"), ("scale-b", "5,2100\n20,2163\n")):
        _online(lab, name + ".csv", readings, {"Broth Weight (g)": ("vessel_weight", "g")})
    _scale(lab)
    formation = _formation_spec(lab)
    closure = balance_spec("closure:v1")
    closure["calculation"]["parameters"].update(element="carbon", max_bracket_gap_hours=10)
    closure["species"] = [{"inputs": formation["inputs"]}]
    definitions = _define(lab, Closure=closure, Titer=_titer(lab, "lactate_conc"))
    assert definitions["Closure"]["active_spec"]["output_basis"] == "mol/mol"
    _activate(lab)
    _compute(lab, definitions)
    cells = _cells(lab, definitions)
    assert cells["Closure"]["freshness"] == "current"
    result = cells["Closure"]["scalar"]
    assert (result["value"], result["reason"], result["role"], result["time_hours"]) == (
        None,
        "run_fact_acquisition_ambiguous",
        "run.volume",
        5.0,
    )
    assert cells["Titer"]["freshness"] == "current"
    assert cells["Titer"]["scalar"]["value"] == 5.0
    assert cells["Titer"]["evidence"]["output_unit"]["symbol"] == "g/L"


@pytest.mark.parametrize(
    ("omitted", "pointer", "code"),
    [
        ("lactate_conc", "/spec_version_ids/0/inputs/concentration", "metric_not_approved"),
        ("vessel_volume", "/run_ids/0/inputs/run.volume", "run_fact_metric_unapproved"),
    ],
)
def test_admission_locates_each_missing_balance_approval(jobs_lab, omitted, pointer, code):
    lab = jobs_lab
    _probe(lab)
    definitions = _define(lab, Formation=_formation(lab, "lactate_conc"))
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


def test_yield_catalogue_scope_includes_feed_composition(yielded):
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


def test_volume_approval_change_stales_only_the_balance(yielded):
    lab, definitions = yielded
    _activate(lab, adopting=("vessel_volume",))
    cells = _cells(lab, definitions)
    assert cells["Yield"]["freshness_reasons"] == ["plan_changed"]
    assert cells["Formation"]["freshness_reasons"] == ["plan_changed"]
    assert cells["Titer"]["freshness"] == "current"


def _sweep(lab):
    from app.services.system_recompute import check_recompute

    with lab.fixture.engine.connect() as connection:
        check_recompute(connection, stopping=lambda: False)


def test_method_release_recomputes_only_its_cells(yielded, monkeypatch):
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


def test_new_generation_shape_restarts_a_settled_sweep(yielded):
    lab, _ = yielded
    _sweep(lab)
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
