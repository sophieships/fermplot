"""Prepare and replay balances that consume run declarations and channel evidence."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.domain import AnalysisResult, MeasurementChannel, MeasurementType, Run
from app.portable.fermplot.closure_receipt import ClosureReceipt
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.services.balance.closure_receipt import ledger_digest, ledger_from_result
from app.services.balance.evaluator import retain_balance_result
from app.services.balance.retained import resolve as balance_resolve
from tests.balance_response_fixtures import (
    _assays,
    _author_version,
    _cells,
    _compute,
    _define,
    _formation_spec,
    _measured_formation,
    _prepare_version,
    _prepared,
    _write,
    balance_spec,
)
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.channel_rules_fixtures import apply
from tests.response_fixtures import _etag
from tests.retained_balance_fixtures import (
    _activate,
    _declare_probe,
    _ingested,
    _online,
    _post_preview,
    _probe,
    _replay,
    _retain_graph,
    _upload,
)
from tests.retained_balance_fixtures import (
    lab as lab,
)
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _staged

pytestmark = pytest.mark.integration


def test_prepare_retains_volume_and_sample_order_after_the_declaration_changes(lab):
    source, profile_id, layout, rules = _probe(lab)
    spec = _formation_spec(lab)
    plan = _activate(lab)
    version = _author_version(lab, spec)
    earlier = _prepare_version(lab, version, plan)
    _retain_graph(lab, earlier)
    assert earlier.result.value == pytest.approx(7.4), earlier.result
    assert earlier.result.sample_order_assumption == {
        "coincident_sample_times": 3,
        "rule_id": "sample_order_default",
        "rule_version": 1,
    }
    staged = _staged(
        lab.client, {}, "after.csv", b"Time (h),Vessel Volume (L)\n0,2\n10,1.9\n20,1.81\n"
    )
    _, revision = _approved_revision(
        lab.client,
        {},
        staged,
        layout,
        profile_id=profile_id,
        channels=rules,
        sample_order="reading_after_sample",
    )
    queued = apply(lab.client, {}, source, revision)
    assert queued.status_code == 202, queued.text
    _ingested(lab, queued.json()["id"])
    after = _prepare_version(lab, version, plan)
    assert after.result.value == pytest.approx(7.8), after.result
    assert after.result.sample_order_assumption is None
    preview = _post_preview(lab, spec)
    assert preview.status_code == 200, preview.text
    assert preview.json()["result"]["value"] == pytest.approx(7.8)
    _declare_probe(lab, source="controller", reading=None)
    _, _, replayed = _replay(lab, earlier)
    assert replayed.value == pytest.approx(7.4)
    assert replayed.sample_order_assumption["coincident_sample_times"] == 3
    stored = json.loads(retain_balance_result(replayed).model_dump_json())
    assert stored["sample_order_assumption"] == {
        "coincident_sample_times": 3,
        "rule_id": "sample_order_default",
        "rule_version": 1,
    }


def test_mass_closure_replays_density_and_evaporation_from_the_measured_source(lab):
    with Session(lab.fixture.engine) as db, db.begin():
        water = MeasurementType(
            code="evaporated_water",
            name="Evaporated water",
            is_reviewed=True,
            quantity_kind="cumulative_amount_removed",
            species="water",
            default_unit_id=lab.units["g"],
        )
        db.add(water)
        db.flush()
        lab.metrics[water.code] = (water.id, water.default_unit_id)
    _online(
        lab,
        "mass-ledger.csv",
        "0,2,1000,0\n10,2.2,900,20\n",
        {
            "Vessel Volume (L)": ("vessel_volume", "L"),
            "Broth density (g/L)": ("broth_density", "g/L"),
            "Evaporated water (g)": ("evaporated_water", "g"),
        },
    )
    _declare_probe(
        lab,
        density={"form": "series", "metric_id": str(lab.metrics["broth_density"][0])},
        evaporation={"form": "series", "metric_id": str(lab.metrics["evaporated_water"][0])},
    )
    spec = balance_spec("mass_closure:v1")
    spec["absent_gases"] = ["oxygen", "carbon_dioxide"]
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 10
    prepared = _prepared(lab, spec, _activate(lab))
    _retain_graph(lab, prepared)
    _declare_probe(lab)
    _, _, replayed = _replay(lab, prepared)

    assert replayed.value == pytest.approx(1)
    assert replayed.mass_closure.measured_end_mass_g == pytest.approx(1980)
    assert replayed.mass_closure.removed_g == pytest.approx(20)


def test_mass_closure_retains_the_default_order_for_a_closing_addition(lab):
    _probe(lab, readings="0,2\n10,2\n")
    _declare_probe(lab, density={"form": "constant", "g_per_l": 1000, "source": "Pycnometer"})
    feed = _write(lab, "POST", "/solutions", 201, name="Feed", lines=[])
    _write(
        lab, "POST", f"/solutions/{feed['id']}/additions", 201, time_hours=10, amount=20, unit="g"
    )
    spec = balance_spec("mass_closure:v1")
    spec["absent_gases"] = ["oxygen", "carbon_dioxide"]
    prepared = _prepared(lab, spec, _activate(lab))

    result = retain_balance_result(prepared.result)
    assert result.value == 1
    assert result.sample_order_assumption is not None
    assert result.sample_order_assumption["coincident_addition_times"] == 1
    assert [c.value for c in prepared.context.choices if c.key == "sample_order"] == [
        "reading_before_sample"
    ]


def test_prepare_refuses_overlapping_volume_acquisitions(lab):
    _probe(lab)
    _probe(lab, "second-probe.csv", readings="5,2\n15,1.9\n25,1.8\n")
    result = _prepared(lab, _formation_spec(lab), _activate(lab)).result
    assert (result.reason, result.role, result.time_hours) == (
        "run_fact_acquisition_ambiguous",
        "run.volume",
        5.0,
    )


def test_prepare_refuses_volume_without_an_eligible_acquisition(lab):
    _declare_probe(lab)
    result = _prepared(lab, _formation_spec(lab), _activate(lab)).result
    assert (result.reason, result.role) == ("run_fact_acquisition_none", "run.volume")


def test_run_volume_accounting_keeps_a_quality_exclusion(lab):
    source, *_ = _probe(lab, readings="0,2\n5,1.95\n10,1.9\n20,1.8\n")
    curated = lab.client.post(
        "/api/curation/measurements/mark-invalid",
        headers=keyed({}),
        json={
            "points": [
                {"data_source_id": source, "column_name": "Vessel Volume (L)", "row_index": 1}
            ],
            "reason": "The probe was being adjusted.",
            "change_reason": "data_curation",
        },
    )
    assert curated.status_code == 200, curated.text
    prepared = _prepared(lab, _formation_spec(lab), _activate(lab))
    _retain_graph(lab, prepared)
    context, _, result = _replay(lab, prepared)
    retained = context.inputs["run.volume"].accounting
    assert (retained.quality_excluded, retained.included) == (1, 3)
    assert result.accounting["run.volume"].quality_excluded == 1
    stored = json.loads(retain_balance_result(result).model_dump_json())["accounting"]["run.volume"]
    assert (stored["quality_excluded"], stored["missing_value"], stored["untimed"]) == (1, 0, 0)
    assert stored["included"] == 3


def test_prepare_refuses_an_unapproved_density(lab):
    lab.client.put(
        lab.url + "/volume-source",
        headers=keyed({}),
        json={
            "source": "weight_over_density",
            "metric_id": str(lab.metrics["vessel_weight"][0]),
            "broth_mass_tared": True,
            "density": {"form": "series", "metric_id": str(lab.metrics["broth_density"][0])},
        },
    ).raise_for_status()
    result = _prepared(
        lab, _formation_spec(lab), _activate(lab, unapproved=("broth_density",))
    ).result
    assert (result.reason, result.role) == ("run_fact_metric_unapproved", "run.density")


def test_measured_density_leaves_net_formation_run_fact_inputs_unchanged(lab):
    spec = _measured_formation(lab)
    _activate(lab, unapproved=("broth_density",))
    before = _post_preview(lab, spec)
    assert before.status_code == 200, before.text

    density = {"form": "series", "metric_id": str(lab.metrics["broth_density"][0])}
    _declare_probe(lab, density=density)
    after = _post_preview(lab, spec)

    assert after.status_code == 200, after.text
    preview = after.json()
    assert preview["snapshot"]["run_fact_inputs"] == before.json()["snapshot"]["run_fact_inputs"]
    assert preview["snapshot"]["run_fact_inputs"] == {
        "run.volume": str(lab.metrics["vessel_volume"][0]),
    }
    assert preview["result"]["value"] == pytest.approx(7.4)


def test_prepare_refuses_initial_volume_feed_without_inoculation(lab):
    _probe(lab)
    _online(
        lab,
        "pump.csv",
        "0,0.01\n10,0.01\n20,0.01\n",
        {"Feed Rate (L/(h·L))": ("feed_volume_rate_per_liter", "L/(h·L)")},
    )
    declaration = lab.client.post(
        lab.url + "/solutions",
        headers=keyed({}),
        json={
            "name": "Feed",
            "channel_metric_id": str(lab.metrics["feed_volume_rate_per_liter"][0]),
            "rate_basis": "initial_volume",
            "lines": [{"kind": "species", "species": "lactate", "unit": "g/L", "value": 5}],
        },
    )
    assert declaration.status_code == 201, declaration.text
    result = _prepared(lab, _formation_spec(lab, inoculate=False), _activate(lab)).result
    assert (result.reason, result.solution, result.inoculation_event_count) == (
        "inoculation_event_missing",
        "solutions.Feed",
        0,
    )


@pytest.fixture
def gas_rig(lab):
    _online(
        lab,
        "gas.csv",
        "0,5,19.8,1.1\n10,5,19.8,1.1\n20,5,19.8,1.1\n",
        {
            "Air Flow (mol/h)": ("airflow_lpm", "mol/h"),
            "O2 (%)": ("o2_percent", "%"),
            "CO2 (%)": ("co2_percent", "%"),
        },
    )

    def measurement(code):
        return {"metric_id": str(lab.metrics[code][0]), "source_kind": "measurements"}

    return {
        "form": "composition",
        "lines": {
            "air": {
                "flow": measurement("airflow_lpm"),
                "flow_basis": "dry",
                "fraction_basis": "dry",
                "oxygen": {"constant": 0.2095},
                "carbon_dioxide": {"constant": 0.0004},
                "inert": None,
                "water": None,
            }
        },
        "outlet": {
            "fraction_basis": "dry",
            "oxygen": measurement("o2_percent"),
            "carbon_dioxide": measurement("co2_percent"),
            "flow": None,
            "inert": None,
            "water": None,
        },
    }


def _declare_gas(lab, gas):
    response = lab.client.put(lab.url + "/gas-source", headers=keyed({}), json={"gas": gas})
    assert response.status_code == 200, response.text


@pytest.fixture
def gas_run(lab, gas_rig):
    _declare_gas(lab, gas_rig)
    return lab


def _closure_spec(lab, metric, *, element="carbon"):
    spec = balance_spec("closure:v1", concentration=lab.metrics[metric][0])
    spec["calculation"]["parameters"].update(element=element, max_bracket_gap_hours=10)
    spec["species"] = [{"inputs": spec.pop("inputs")}]
    spec["inputs"] = {}
    return spec


def test_prepare_uses_run_gas_and_refuses_a_second_declaration(gas_run):
    lab = gas_run
    _probe(lab)
    _formation_spec(lab)
    spec = _closure_spec(lab, "lactate_conc")
    plan = _activate(lab)
    prepared = _prepared(lab, spec, plan)
    assert prepared.result.gas is not None, prepared.result
    _retain_graph(lab, prepared)
    context, _, replayed = _replay(lab, prepared)
    assert replayed.gas is not None
    assert replayed.gas.net_carbon_dioxide_release_g.values[-1] == pytest.approx(46.596, abs=0.01)
    assert context.inputs["gas.outlet.oxygen"].accounting.included == 3
    conflict = _prepared(
        lab, spec | {"absent_gases": ["carbon_dioxide"]}, plan, label="Absent"
    ).result
    assert (conflict.reason, conflict.sources) == (
        "run_fact_gas_conflict",
        ("spec.absent_gases", "run.gas_source"),
    )


def test_explicit_run_gas_matches_inline_exchange_and_stales_after_correction(jobs_lab, gas_rig):
    lab = jobs_lab
    _probe(lab)
    _assays(lab, "S0,0,15.013\nS10,10,7.5065\nS20,20,0\n", "glucose")
    spec = _closure_spec(lab, "glucose")
    _activate(lab)
    inline = _post_preview(lab, spec | {"gas": gas_rig})
    assert inline.status_code == 200, inline.text
    expected = inline.json()["result"]
    assert (expected["outcome"], expected["reason"]) == ("value", None)

    _declare_gas(lab, gas_rig)
    using_run = spec | {"gas": {"form": "from_run_declaration"}}
    definitions = _define(lab, Carbon=using_run)
    assert definitions["Carbon"]["active_spec"]["spec"]["gas"] == using_run["gas"]
    _compute(lab, definitions)
    current = _cells(lab, definitions)["Carbon"]
    assert current["freshness"] == "current"
    for exchange in ("net_oxygen_uptake_g", "net_carbon_dioxide_release_g"):
        amounts = expected["gas"][exchange]["values"]
        assert amounts[-1] > 0
        assert current["scalar"]["gas"][exchange]["values"] == pytest.approx(amounts)

    gas_rig["lines"]["air"]["oxygen"]["constant"] = 0.22
    _declare_gas(lab, gas_rig)
    stale = _cells(lab, definitions)["Carbon"]
    assert stale["freshness"] == "stale"
    assert stale["freshness_reasons"] == ["run_changed"]


def test_explicit_run_gas_refuses_with_the_run_name_then_the_invalid_field(jobs_lab, gas_rig):
    lab = jobs_lab
    spec = _closure_spec(lab, "glucose") | {"gas": {"form": "from_run_declaration"}}
    _activate(lab)
    missing = _post_preview(lab, spec)
    assert missing.status_code == 200, missing.text
    result = missing.json()["result"]
    assert (result["outcome"], result["reason"], result["run_id"]) == (
        "missing",
        "gas_source_missing",
        str(lab.run),
    )
    run = lab.client.get(lab.url).json()
    assert run["name"] in result["message"]

    _declare_gas(lab, gas_rig)
    _remove_oxygen_channel(lab)
    gas_series = lab.client.get(lab.url + "/gas-series")
    assert gas_series.status_code == 422, gas_series.text
    invalid = _post_preview(lab, spec)
    assert invalid.status_code == 200, invalid.text
    result = invalid.json()["result"]
    detail = gas_series.json()["detail"]
    assert (result["outcome"], result["reason"], result["role"], result["message"]) == (
        "incompatible",
        detail["code"],
        detail["field"],
        detail["message"],
    )


def _remove_oxygen_channel(lab):
    with Session(lab.fixture.engine) as db, db.begin():
        db.execute(
            delete(MeasurementChannel).where(
                MeasurementChannel.run_id == lab.run,
                MeasurementChannel.measurement_type_id == lab.metrics["o2_percent"][0],
            )
        )


def test_cohort_gas_default_requires_declarations_even_on_current_references(jobs_lab, gas_rig):
    lab = jobs_lab
    path = lab.root + "/responses"
    assert lab.client.get(path).json()["cohort_has_gas_sources"] is False
    _declare_gas(lab, gas_rig)
    assert lab.client.get(path).json()["cohort_has_gas_sources"] is True

    with Session(lab.fixture.engine) as db, db.begin():
        run = db.get_one(Run, lab.run)
        reference = uuid4()
        db.add(Run(id=reference, workspace_id=run.workspace_id, name="Reference"))
    linked = lab.client.post(
        lab.root + "/reference-runs",
        headers=keyed({"If-Match": _etag(lab.client, lab.experiment)}),
        json={"run_id": str(reference), "label": "Reference", "position": 1},
    )
    assert linked.status_code == 200, linked.text
    assert lab.client.get(path).json()["cohort_has_gas_sources"] is False


def test_nitrogen_closure_stales_on_balance_resolver_upgrade(jobs_lab, gas_rig, monkeypatch):
    lab = jobs_lab
    _declare_gas(lab, gas_rig)
    _probe(lab)
    _upload(
        lab,
        "ammonia.csv",
        "sample_code,sample_time_hours,analyte,value,unit\n"
        "S0,0,ammonia_conc,5,g/L\nS10,10,ammonia_conc,3,g/L\nS20,20,ammonia_conc,1,g/L\n",
    )
    spec = _closure_spec(lab, "ammonia_conc", element="nitrogen") | {
        "absent_gases": ["carbon_dioxide"]
    }
    _activate(lab)
    definitions = _define(lab, Nitrogen=spec)
    with monkeypatch.context() as previous_release:
        previous_release.setattr(balance_resolve, "BALANCE_RESOLVER_VERSION", 4)
        _compute(lab, definitions)
        previous = _cells(lab, definitions)["Nitrogen"]
        assert previous["freshness"] == "current"
        result = previous["scalar"]
        assert (result["outcome"], result["value"], result["gas"]) == ("value", 0.0, None)

    stale = _cells(lab, definitions)["Nitrogen"]
    assert stale["freshness"] == "stale"
    assert stale["freshness_reasons"] == ["resolver_changed"]
    assert stale["scalar"] == previous["scalar"]


def test_nitrogen_closure_with_explicit_run_gas_ignores_missing_and_invalid_sources(
    jobs_lab, gas_rig
):
    lab = jobs_lab
    _probe(lab)
    _assays(lab, "S0,0,5\nS10,10,3\nS20,20,1\n", "ammonia_conc")
    spec = _closure_spec(lab, "ammonia_conc", element="nitrogen")
    declared = spec | {"gas": {"form": "from_run_declaration"}}
    _activate(lab)

    inline = _post_preview(lab, spec | {"gas": gas_rig})
    missing = _post_preview(lab, declared)
    assert inline.status_code == 200, inline.text
    assert missing.status_code == 200, missing.text
    expected = inline.json()["result"]
    evaluated = missing.json()["result"]
    assert (evaluated["outcome"], evaluated["value"], evaluated["gas"]) == ("value", 0.0, None)
    for key in ("outcome", "reason", "value", "closure", "gas"):
        assert evaluated[key] == expected[key]

    definitions = _define(lab, Baseline=spec, Declared=declared)
    for declaration in (None, gas_rig):
        if declaration is not None:
            _declare_gas(lab, declaration)
            _remove_oxygen_channel(lab)
        _compute(lab, definitions)
        cells = _cells(lab, definitions)
        assert cells["Declared"]["scalar"] == cells["Baseline"]["scalar"] == evaluated
        with Session(lab.fixture.engine) as db:
            baseline, result = (
                db.get_one(AnalysisResult, UUID(cells[label]["analysis_result_id"]))
                for label in ("Baseline", "Declared")
            )
            assert baseline.catalogue_digest and baseline.plan_approval_digest
            assert (result.catalogue_digest, result.plan_approval_digest) == (
                baseline.catalogue_digest,
                baseline.plan_approval_digest,
            )

            ledgers = [
                ledger_from_result(
                    RetainedBalanceResult.model_validate_json(json.dumps(row.scalar_outputs)),
                    root_sha256=row.analysis_run.input_query["root_sha256"],
                )
                for row in (baseline, result)
            ]
            receipt = ClosureReceipt.model_validate_json(ledgers[0].receipt().model_dump_json())
            assert receipt.verify(ledger_digest(ledgers[0]), digest=ledger_digest) == "agreed"
            assert receipt.verify(ledger_digest(ledgers[1]), digest=ledger_digest) == "mismatch"


@pytest.mark.parametrize(
    ("role", "metric", "absent", "sources"),
    [
        ("oxygen_uptake", "o2_uptake_total", [], ("spec.inputs.oxygen_uptake", "run.gas_source")),
        (
            "carbon_dioxide_release",
            "co2_release_total",
            ["oxygen"],
            ("spec.inputs.carbon_dioxide_release", "spec.absent_gases", "run.gas_source"),
        ),
    ],
)
def test_mass_closure_refuses_explicit_exchange_with_run_gas(
    gas_run, role, metric, absent, sources
):
    lab = gas_run
    spec = balance_spec("mass_closure:v1", **{role: lab.metrics[metric][0]})
    spec["inputs"][role]["source_kind"] = "measurements"
    spec["absent_gases"] = absent
    result = _prepared(lab, spec, _activate(lab)).result
    assert (result.reason, result.sources) == ("run_fact_gas_conflict", sources)
