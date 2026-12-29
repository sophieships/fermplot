"""Current scientific output of frozen real ingestion inputs."""

from time import monotonic

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.engines import create_utc_engine
from app.models.domain import MeasurementType
from tests.balance_response_fixtures import _assays, _cells, _compute, _define, balance_spec
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.retained_balance_fixtures import _activate, _declare_probe, _online
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_regression.profile import BalanceCase, load_profile
from tests.scientific_regression.runner import collect_case, fixture_setup

pytestmark = [pytest.mark.integration, pytest.mark.reference]


@pytest.mark.parametrize(
    ("form", "codes", "unit", "readings"),
    [
        pytest.param(
            "rates", ("our", "cer"), "mmol/L*hr", "0,2,25,50\n10,2,25,50\n", id="per-liter"
        ),
        pytest.param(
            "rates",
            ("vessel_our", "vessel_cer"),
            "mol/h",
            "0,2,0.05,0.1\n10,2,0.05,0.1\n",
            id="whole-vessel",
        ),
        pytest.param(
            "totals",
            ("o2_uptake_total", "co2_release_total"),
            "kg",
            "0,2,0,0\n10,2,0.015999,0.044009\n",
            id="cumulative",
        ),
    ],
)
def test_closure_from_catalogued_gas_exchange(jobs_lab, form, codes, unit, readings):
    lab = jobs_lab
    with Session(lab.fixture.engine) as db, db.begin():
        for code in codes:
            metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
            metric.default_unit_id = lab.units[unit]
            metric.is_reviewed = True
            lab.metrics[code] = (metric.id, metric.default_unit_id)

    _online(
        lab,
        "controller.csv",
        readings,
        {
            "Vessel Volume (L)": ("vessel_volume", "L"),
            f"Oxygen uptake ({unit})": (codes[0], unit),
            f"Carbon dioxide release ({unit})": (codes[1], unit),
        },
    )
    _declare_probe(lab)
    _assays(lab, "S0,0,15.013\nS10,10,0\n", "glucose")
    spec = balance_spec("closure:v1", concentration=lab.metrics["glucose"][0])
    spec["calculation"]["parameters"].update(element="carbon", max_bracket_gap_hours=10)
    spec["species"] = [{"inputs": spec["inputs"]}]
    spec["inputs"] = {}
    spec["gas"] = {"form": form}
    for exchange, code in zip(("oxygen_uptake", "carbon_dioxide_release"), codes, strict=True):
        metric = {"metric_id": str(lab.metrics[code][0]), "source_kind": "measurements"}
        if form == "totals":
            spec["gas"][exchange] = {"total": metric, "sign": "as_named"}
            continue
        volume = {"metric_id": str(lab.metrics["vessel_volume"][0]), "source_kind": "measurements"}
        spec["gas"][exchange] = {
            "rate": metric,
            "sign": "as_named",
            "divided_by": volume if unit == "mmol/L*hr" else None,
        }
    definitions = _define(lab, Closure=spec)
    _activate(lab)
    _compute(lab, definitions)

    result = _cells(lab, definitions)["Closure"]["scalar"]
    assert result["outcome"] == "value"
    assert result["gas"]["net_carbon_dioxide_release_g"]["values"][-1] == pytest.approx(44.009)
    assert result["gas"]["net_oxygen_uptake_g"]["values"][-1] == pytest.approx(15.999)
    assert result["closure"]["terms"]["carbon_dioxide"]["removed_mol"] == pytest.approx(1)
    assert result["value"] == pytest.approx(1)


def test_closure_from_catalogued_gas_percentages(jobs_lab):
    lab = jobs_lab
    _online(
        lab,
        "composition.csv",
        "0,2,1,20,10\n10,2,1,20,10\n",
        {
            "Vessel Volume (L)": ("vessel_volume", "L"),
            "Air Flow (mol/h)": ("airflow_lpm", "mol/h"),
            "O2 (%)": ("o2_percent", "%"),
            "CO2 (%)": ("co2_percent", "%"),
        },
    )
    _declare_probe(lab)
    _assays(lab, "S0,0,15.013\nS10,10,0\n", "glucose")
    flow, oxygen, carbon_dioxide = (
        {"metric_id": str(lab.metrics[code][0]), "source_kind": "measurements"}
        for code in ("airflow_lpm", "o2_percent", "co2_percent")
    )
    spec = balance_spec("closure:v1", concentration=lab.metrics["glucose"][0])
    spec["calculation"]["parameters"].update(element="carbon", max_bracket_gap_hours=10)
    spec["species"] = [{"inputs": spec["inputs"]}]
    spec["inputs"] = {}
    spec["gas"] = {
        "form": "composition",
        "lines": {
            "air": {
                "flow": flow,
                "flow_basis": "dry",
                "fraction_basis": "dry",
                "oxygen": {"constant": 0.3},
                "carbon_dioxide": {"constant": 0},
                "inert": None,
                "water": None,
            }
        },
        "outlet": {
            "fraction_basis": "dry",
            "oxygen": oxygen,
            "carbon_dioxide": carbon_dioxide,
            "flow": None,
            "inert": None,
            "water": None,
        },
    }
    definitions = _define(lab, Closure=spec)
    _activate(lab)
    _compute(lab, definitions)

    result = _cells(lab, definitions)["Closure"]["scalar"]
    assert result["value"] == pytest.approx(1)
    assert result["gas"]["net_oxygen_uptake_g"]["values"][-1] == pytest.approx(31.998)
    assert result["gas"]["net_carbon_dioxide_release_g"]["values"][-1] == pytest.approx(44.009)


@pytest.mark.parametrize("case", load_profile().cases, ids=lambda case: case.key)
def test_scientific_regression(guarded_database, tmp_path, monkeypatch, request, case):
    engine = None
    actual = None
    inputs = None
    stage = "ingestion"
    try:
        if isinstance(case, BalanceCase):
            from tests.scientific_regression.balance_runner import collect_balance_case

            balance_lab = request.getfixturevalue("jobs_lab")
            stage = "collection"
            actual, inputs, metadata = collect_balance_case(balance_lab, case)
        else:
            engine = create_utc_engine(guarded_database.database_url)
            fixture = fixture_setup(engine, tmp_path / "sources", case, monkeypatch)
            stage = "collection"
            actual, inputs, metadata, publications = collect_case(fixture, case)
            from tests.scientific_regression.readback import readback

            stage = "readback"
            started = monotonic()
            actual["reads"] = readback(fixture, case, publications, actual)
            metadata["readback_seconds"] = monotonic() - started
        from tests.scientific_regression.report import compare

        stage = "comparison"
        compare(case, actual, inputs, metadata)
    except Exception as error:
        from tests.scientific_regression.report import record_failure

        record_failure(case, stage, error, actual, inputs)
        raise
    finally:
        if engine is not None:
            engine.dispose()


@pytest.mark.integration
def test_real_quality_decision_drift_reaches_detector(
    guarded_database, reset_guarded_database, tmp_path, monkeypatch
):
    from app.core.quality import build_validation_flag
    from app.services.quality_rules.engine import RuleEngine
    from tests.scientific_regression.report import (
        current,
        differences,
        invocation_manifest,
        render_diff,
        write_json,
    )

    case = next(case for case in load_profile().cases if case.key == "quality-1001_clean")
    response = next(response for response in case.responses if response.key == "product-max")
    case = case.model_copy(update={"responses": (response,)})
    original = RuleEngine.evaluate

    def changed_decision(self, points, metric, configs):
        flags = original(self, points, metric, configs)
        if metric.code == "product_concentration":
            flags.append(
                {
                    "point": 0,
                    "removes_reading": True,
                    "flag": build_validation_flag(
                        rule="regression_probe",
                        severity="warn",
                        message="Injected quality decision for detector proof",
                    ),
                }
            )
        return flags

    def collect(root):
        engine = create_utc_engine(guarded_database.database_url)
        try:
            return collect_case(fixture_setup(engine, root, case, monkeypatch), case)
        finally:
            engine.dispose()

    control, _, _, _ = collect(tmp_path / "control-sources")
    reset_guarded_database()
    monkeypatch.setattr(RuleEngine, "evaluate", changed_decision)
    actual, inputs, _, _ = collect(tmp_path / "sources")
    response = case.responses[0].key
    before, after = control["responses"][response], actual["responses"][response]
    assert before["result"]["value"] == after["result"]["value"]
    assert before["result"]["origin_ids"] == after["result"]["origin_ids"]
    changes = differences(before, after)
    paths = {path for path, _, _ in changes}
    assert paths == {
        "prepared_input_digest",
        "result.accounting.included",
        "result.accounting.quality_excluded",
    }
    assert after["result"]["accounting"]["quality_excluded"] == 1
    directory = current()
    write_json(
        directory / "pipeline-perturbation.proof.json",
        {
            **invocation_manifest(),
            "status": "detected",
            "case": case.key,
            "response": response,
            "unchanged_value": after["result"]["value"],
            "changed_fields": sorted(paths),
        },
    )
    write_json(directory / "pipeline-perturbation.inputs.json", inputs)
    (directory / "pipeline-perturbation.diff.md").write_text(
        render_diff(f"{case.key}/{response}", changes)
    )
