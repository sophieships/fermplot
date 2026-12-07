"""Current scientific output of frozen real ingestion inputs."""

from time import monotonic

import pytest
from sqlalchemy import create_engine

from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.scientific_regression.profile import BalanceCase, load_profile
from tests.scientific_regression.runner import collect_case, fixture_setup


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
