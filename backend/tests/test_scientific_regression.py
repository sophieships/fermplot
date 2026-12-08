"""Current scientific output of frozen real ingestion inputs."""

from time import monotonic

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType
from tests.balance_response_fixtures import _assays, _cells, _compute, _define, balance_spec
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.retained_balance_fixtures import _activate, _declare_probe, _online
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_regression.profile import BalanceCase, load_profile
from tests.scientific_regression.runner import collect_case, fixture_setup


@pytest.mark.integration
@pytest.mark.core
def test_closure_from_catalogued_volumetric_gas_rates(jobs_lab):
    lab = jobs_lab
    with Session(lab.fixture.engine) as db, db.begin():
        for code in ("our", "cer"):
            metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
            metric.default_unit_id = lab.units["mmol/L*hr"]
            metric.is_reviewed = True
            lab.metrics[code] = (metric.id, metric.default_unit_id)

    _online(
        lab,
        "controller.csv",
        "0,2,25,50\n10,2,25,50\n",
        {
            "Vessel Volume (L)": ("vessel_volume", "L"),
            "OUR (mmol/L*hr)": ("our", "mmol/L*hr"),
            "CER (mmol/L*hr)": ("cer", "mmol/L*hr"),
        },
    )
    _declare_probe(lab)
    _assays(lab, "S0,0,15.013\nS10,10,0\n", "glucose")
    spec = balance_spec("closure:v1")
    spec["calculation"]["parameters"].update(element="carbon", max_bracket_gap_hours=10)
    glucose = balance_spec("closure:v1", concentration=lab.metrics["glucose"][0])
    spec["species"] = [{"inputs": glucose["inputs"]}]
    spec["gas"] = {"form": "rates"}
    for exchange, code in (("oxygen_uptake", "our"), ("carbon_dioxide_release", "cer")):
        spec["gas"][exchange] = {
            "rate": {"metric_id": str(lab.metrics[code][0]), "source_kind": "measurements"},
            "sign": "as_named",
            "divided_by": {
                "metric_id": str(lab.metrics["vessel_volume"][0]),
                "source_kind": "measurements",
            },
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


@pytest.mark.integration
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
            engine = create_engine(guarded_database.database_url)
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
        engine = create_engine(guarded_database.database_url)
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
