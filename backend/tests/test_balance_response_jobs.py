"""Publish retained balances through response commands and the job worker."""

from copy import copy
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, Run, Species, SpeciesPart, SystemRecomputeState
from app.services import scientific_balance
from tests.balance_response_fixtures import balance_spec
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, profile
from tests.response_fixtures import (
    _etag,
    _put_responses,
    _versions,
    claim_response,
    publish_claimed_response,
)
from tests.retained_balance_fixtures import _activate, _online, _probe, _upload
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.test_retained_run_facts import _formation_spec
from tests.test_run_balance_facts import DENSITY, ORIGIN
from tests.test_system_recompute import _status
from tests.unit_resolution_support import keyed

pytestmark = pytest.mark.integration


@pytest.fixture
def jobs_lab(lab, guarded_database):
    lab.database_url = guarded_database.database_url
    lab.root = f"/api/experiments/{lab.experiment}"
    with Session(lab.fixture.engine) as db, db.begin():
        for code in ("ethanol_conc", "dry_cell_weight"):
            metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
            metric.default_unit_id = lab.units["g/L"]
            metric.is_reviewed = True
            lab.metrics[code] = (metric.id, metric.default_unit_id)
    return lab


def _write(lab, method, path, status, **body):
    reply = lab.client.request(method, lab.url + path, json=body, headers=keyed({}))
    assert reply.status_code == status, reply.text
    return reply.json()["result"]


def _inoculate(lab):
    _write(lab, "POST", "/events", 201, event_type="inoculation", event_ts_utc=ORIGIN)


def _assays(lab, rows, *codes, draw=False):
    headers = ["Sample", "Time (h)"]
    roles = [SAMPLE_CODE, HOURS]
    if draw:
        headers.append("Draw")
        roles.append({"role": "sample_volume", "unit": "L"})
    headers.extend(codes)
    roles.extend(analyte(code, "g/L") for code in codes)
    _upload(
        lab,
        "assays.csv",
        ",".join(headers) + "\n" + rows,
        layout=profile(headers, roles, target="samples", units="none"),
    )


def _define(lab, **specs):
    reply = _put_responses(
        lab.client,
        lab.experiment,
        {
            "responses": [
                {"label": label, "position": index, "is_primary": index == 1, "spec": spec}
                for index, (label, spec) in enumerate(specs.items(), 1)
            ]
        },
    )
    assert reply.status_code == 200, reply.text
    return _versions(lab.client, lab.experiment)


def _refresh(lab, definitions, *runs):
    return lab.client.post(
        lab.root + "/responses/refresh",
        headers=keyed({"If-Match": _etag(lab.client, lab.experiment)}),
        json={
            "run_ids": [str(run) for run in (runs or (lab.run,))],
            "spec_version_ids": [item["active_spec"]["id"] for item in definitions.values()],
        },
    )


def _publish(lab):
    fixture = lab.fixture
    claim = publish_claimed_response(
        fixture.engine,
        claim_response(fixture.engine),
        database_url=lab.database_url,
        storage_root=fixture.root,
    )
    reply = lab.client.get(f"/api/response-jobs/{claim.job_id}")
    assert reply.status_code == 200, reply.text
    job = reply.json()
    assert job["state"] == "succeeded" and job["result"]
    return job


def _compute(lab, definitions, *runs):
    response = _refresh(lab, definitions, *runs)
    assert response.status_code == 202, response.text
    for _ in range(len(definitions) * max(1, len(runs))):
        _publish(lab)


def _cells(lab, definitions, run=None):
    reply = lab.client.get(lab.root + "/matrix")
    assert reply.status_code == 200, reply.text
    row = next(row for row in reply.json()["rows"] if row["id"] == str(run or lab.run))
    labels = {definition["id"]: label for label, definition in definitions.items()}
    return {labels[cell["response_id"]]: cell for cell in row["cells"]}


def _titer(lab, code):
    metric, unit = lab.metrics[code]
    return {
        "input": {"metric_id": str(metric), "source_kind": "assay_results"},
        "calculation": {"method": "max:v1"},
        "output": {"unit_id": str(unit)},
    }


def _formation(lab, code):
    spec = balance_spec("net_formation:v1", concentration=lab.metrics[code][0])
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    return spec


def _feed(lab, *, species="glucose"):
    result = _write(
        lab,
        "POST",
        "/solutions",
        201,
        name="Feed",
        lines=[{"kind": "species", "species": species, "value": 400, "unit": "g/L"}],
    )
    return result["id"]


def _addition(lab, feed, amount):
    return _write(
        lab, "POST", f"/solutions/{feed}/additions", 201, time_hours=5, amount=amount, unit="L"
    )


def _scale(lab):
    _write(
        lab,
        "PUT",
        "/volume-source",
        200,
        source="weight_over_density",
        metric_id=str(lab.metrics["vessel_weight"][0]),
        broth_mass_tared=True,
        density=DENSITY,
    )


def test_measured_formation_publishes_choices_and_an_addition_stales_it(jobs_lab):
    lab = jobs_lab
    _probe(lab)
    definitions = _define(lab, Formation=_formation_spec(lab))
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
    _online(lab, "scale.csv", "0,2060\n10,2163\n", {"Broth Weight (g)": ("vessel_weight", "g")})
    _scale(lab)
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
    for vessel in (lab, other):
        _assays(vessel, f"S0,0,1\nS10,10,{4 if vessel is lab else 5}\n", "ethanol_conc")
        _inoculate(vessel)
    definitions = _define(lab, Formation=_formation(lab, "ethanol_conc"))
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
    _probe(lab, readings="0,1.5\n2,1.4\n4,1.3\n6,1.2\n")
    _assays(lab, "S0,0,0.1,0.5\nS2,2,0.1,1\nS4,4,0.1,2\nS6,6,0.1,4\n", "dry_cell_weight", draw=True)
    growth = balance_spec(
        "growth_rate_on_amounts:v1", concentration=lab.metrics["dry_cell_weight"][0]
    )
    growth["calculation"]["parameters"]["max_bracket_gap_hours"] = 2
    definitions = _define(lab, Growth=growth)
    _activate(lab)
    _compute(lab, definitions)
    result = _cells(lab, definitions)["Growth"]["scalar"]
    assert result["value"] == pytest.approx(0.346574, abs=5e-7)
    assert (result["unit"], result["withdrawal_source"]) == ("1/h", "samples")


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


@pytest.mark.core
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
    with Session(lab.fixture.engine) as db, db.begin():
        db.add(
            Species(
                code="feed_sugar", name="Feed sugar", formula="C6H12O6", formula_kind="molecular"
            )
        )
        db.flush()
        db.add(SpeciesPart(species_code="feed_sugar", gives_species="glucose", gives_moles=1))
    _probe(lab, readings="0,2\n10,2.05\n")
    _assays(lab, "S0,0,1,10\nS10,10,6,5\n", "ethanol_conc", "glucose")
    _inoculate(lab)
    _addition(lab, _feed(lab, species="feed_sugar"), 0.05)
    yield_spec = balance_spec(
        "yield:v1",
        formed_concentration=lab.metrics["ethanol_conc"][0],
        consumed_concentration=lab.metrics["glucose"][0],
    )
    yield_spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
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


@pytest.mark.core
def test_method_release_recomputes_only_its_cells(yielded, monkeypatch):
    lab, definitions = yielded
    _sweep(lab)
    before = _cells(lab, definitions)
    method = "net_formation:v1"
    original = scientific_balance.BALANCE_METHODS[method]
    monkeypatch.setitem(
        scientific_balance.BALANCE_METHODS,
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
