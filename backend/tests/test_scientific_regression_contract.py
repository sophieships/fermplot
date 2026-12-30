"""Focused scientific inventory, identity and change-detector contracts."""

from uuid import uuid4

import pytest

from tests.scientific_regression.coverage import LINEAR_ERROR, LOG_ERROR
from tests.scientific_regression.profile import Case, load_profile, validate_profile
from tests.scientific_regression.records import CLASSIFICATION, Identities, check_classification


def test_frozen_profile_is_present_unique_and_hash_pinned():
    profile = load_profile()
    with pytest.raises(ValueError, match="duplicate scientific case"):
        validate_profile(profile.model_copy(update={"cases": profile.cases * 2}))
    case = next(case for case in profile.cases if isinstance(case, Case))
    missing = case.artifacts[0].model_copy(update={"path": "missing-scientific-fixture.csv"})
    with pytest.raises(FileNotFoundError, match="missing-scientific-fixture"):
        validate_profile(
            profile.model_copy(
                update={"cases": (case.model_copy(update={"artifacts": (missing,)}),)}
            )
        )
    changed = case.artifacts[0].model_copy(update={"sha256": "0" * 64})
    with pytest.raises(ValueError, match="fixture hash mismatch"):
        validate_profile(
            profile.model_copy(
                update={"cases": (case.model_copy(update={"artifacts": (changed,)}),)}
            )
        )


def test_every_retained_field_has_exactly_one_treatment():
    for model, groups in CLASSIFICATION.items():
        check_classification(model)
        with pytest.raises(ValueError, match="unclassified"):
            check_classification(
                model, {**groups, "science": groups["science"] + " future_science"}
            )


def test_lineage_rejects_missing_and_ambiguous_origins():
    identities = Identities()
    first = uuid4()
    identities.add(first, "run/source/row:1/column:Product")
    with pytest.raises(ValueError, match="ambiguous origin"):
        identities.add(uuid4(), "run/source/row:1/column:Product")
    with pytest.raises(ValueError, match="missing lineage"):
        identities.canonical(str(uuid4()))
    assert identities.canonical(first) == "run/source/row:1/column:Product"


def test_exact_values_preserve_zero_missing_and_outcome():
    canonical = Identities().canonical
    assert canonical(0.0) != canonical(None)
    assert canonical(-0.0) != canonical(0.0)
    assert canonical({"outcome": "missing", "value": None}) != canonical(
        {"outcome": "incompatible", "value": None}
    )


@pytest.mark.parametrize(
    "field, replacement",
    [
        (("value", "hexadecimal"), "0x1.0000000000001p+0"),
        (("origin", "row"), 2),
        (("exclusions", "withheld"), 1),
        (("unit", "factor_numerator"), 2),
        (("outcome",), "missing"),
    ],
)
def test_detector_names_scientific_drift_even_when_scalar_is_unchanged(field, replacement):
    from copy import deepcopy

    from tests.scientific_regression.report import differences

    expected = {
        "responses": {
            "max": {
                "value": {"kind": "finite", "hexadecimal": "0x1.0000000000000p+0"},
                "origin": {"row": 1},
                "exclusions": {"withheld": 0},
                "unit": {"factor_numerator": 1},
                "outcome": "value",
            }
        }
    }
    actual = deepcopy(expected)
    target = actual["responses"]["max"]
    for component in field[:-1]:
        target = target[component]
    target[field[-1]] = replacement
    changed = differences(expected, actual)
    assert [path for path, _, _ in changed] == ["responses.max." + ".".join(field)]


def test_detector_refuses_missing_and_extra_response_sets():
    from tests.scientific_regression.report import differences

    expected = {"responses": {"max": {"outcome": "value"}}}
    assert differences(expected, {"responses": {}})[0][0] == "responses.max"
    assert (
        differences(expected, {"responses": {"max": {"outcome": "value"}, "extra": {}}})[0][0]
        == "responses.extra"
    )


def test_incidental_identity_changes_keep_lineage_science_identical():
    first, second = Identities(), Identities()
    ids = [uuid4(), uuid4()]
    for mapper, identity in zip((first, second), ids, strict=True):
        mapper.add(identity, "source:fixed-sha/row:3/column:temperature")
    assert first.canonical({"origin": ids[0], "value": 0.0}) == second.canonical(
        {"origin": ids[1], "value": 0.0}
    )


def test_report_numeric_delta_explains_zero_baseline():
    from tests.scientific_regression.report import numeric_delta

    delta = numeric_delta("value.hexadecimal", float(0).hex(), float(1).hex())
    assert "absolute delta 1.0" in delta
    assert "undefined (zero baseline)" in delta


def test_overlapping_invocations_cannot_mix_results(monkeypatch, tmp_path):
    import json

    from tests.scientific_regression import report

    monkeypatch.delenv("SCIENTIFIC_REGRESSION_CANDIDATE", raising=False)
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_OUTPUT", str(tmp_path))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "first-worker")
    first = report.prepare()
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "second-worker")
    second = report.prepare()
    assert json.loads((tmp_path / "current.json").read_text())["invocation"] == "second-worker"
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "first-worker")
    assert report.current() == first != second
    with pytest.raises(AssertionError, match="case inventory"):
        report.verify()
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "../../tracked")
    with pytest.raises(ValueError, match="invalid scientific"):
        report.prepare()


def test_failed_sentinel_keeps_actual_inputs_and_failed_metadata(monkeypatch, tmp_path):
    import json

    from tests.scientific_regression import report
    from tests.scientific_regression.profile import FIXTURES

    monkeypatch.setenv("SCIENTIFIC_REGRESSION_OUTPUT", str(tmp_path))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "sentinel-failure")
    monkeypatch.delenv("SCIENTIFIC_REGRESSION_CANDIDATE", raising=False)
    directory = report.prepare()
    case = load_profile().cases[0]
    actual = json.loads((FIXTURES / f"{case.key}.json").read_text())
    actual["responses"]["product-max"]["result"]["value"]["hexadecimal"] = float(0).hex()
    with pytest.raises(AssertionError, match="independent sentinel"):
        report.compare(case, actual, {"product-max": [{"quality": "good"}]}, {})
    assert json.loads((directory / f"{case.key}.actual.json").read_text()) == actual
    assert (directory / f"{case.key}.inputs.json").is_file()
    metadata = json.loads((directory / f"{case.key}.metadata.json").read_text())
    assert metadata["status"] == "failed" and metadata["validation_error"]
    assert "Numeric value" in (directory / f"{case.key}.diff.md").read_text()
    assert "Independent validation" in (directory / f"{case.key}.diff.md").read_text()


def test_candidate_generation_is_separate_and_requires_complete_inventory(monkeypatch, tmp_path):
    import json

    from tests.scientific_regression import report
    from tests.scientific_regression.profile import FIXTURES

    monkeypatch.setenv("SCIENTIFIC_REGRESSION_OUTPUT", str(tmp_path / "reports"))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_CANDIDATE", str(tmp_path / "candidates"))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "candidate-review")
    report.prepare()
    case = next(case for case in load_profile().cases if case.key == "quality-1001_clean")
    path = FIXTURES / f"{case.key}.json"
    original = path.read_bytes()
    actual = json.loads(original)
    actual["ingestion"]["measurement_points"] += 1
    with pytest.raises(AssertionError, match="ingestion.measurement_points"):
        report.compare(case, actual, {}, {"runtime_build_probe": "incidental"})
    assert path.read_bytes() == original
    assert (
        json.loads((tmp_path / "candidates/candidate-review" / f"{case.key}.json").read_text())
        == actual
    )
    with pytest.raises(AssertionError, match="case inventory"):
        report.verify_candidate()
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_CANDIDATE", str(FIXTURES))
    with pytest.raises(ValueError, match="cannot overwrite tracked"):
        report.candidate_directory()
    assert path.read_bytes() == original


def test_complete_drift_candidates_require_matching_detected_pipeline_proof(monkeypatch, tmp_path):
    import json

    from tests.scientific_regression import coverage, report
    from tests.scientific_regression.profile import FIXTURES

    monkeypatch.setenv("SCIENTIFIC_REGRESSION_OUTPUT", str(tmp_path / "reports"))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_CANDIDATE", str(tmp_path / "candidates"))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "candidate-proof")
    directory = report.prepare()
    # Historical records exercise report mechanics independently of live CSV sentinels.
    # Integration and the failed-sentinel test retain independent scientific validation.
    monkeypatch.setattr(coverage, "check_case", lambda case, actual: None)
    for index, case in enumerate(load_profile().cases):
        actual = json.loads((FIXTURES / f"{case.key}.json").read_text())
        if index == 0:
            actual["ingestion"]["expected_measurements"] += 1
            with pytest.raises(AssertionError, match="ingestion.expected_measurements"):
                report.compare(case, actual, {}, {})
        else:
            report.compare(case, actual, {}, {})

    proof_path = directory / "pipeline-perturbation.proof.json"
    diff_path = directory / "pipeline-perturbation.diff.md"
    proof = {
        "invocation": report.invocation(),
        "profile_sha256": report.profile_digest(),
        "status": "detected",
    }
    with pytest.raises(FileNotFoundError, match="pipeline-perturbation.proof.json"):
        report.verify_candidate()
    report.write_json(proof_path, proof)
    with pytest.raises(AssertionError):
        report.verify_candidate()
    diff_path.write_text("Perturbation detected")
    report.verify_candidate()
    for field, invalid in (
        ("status", "failed"),
        ("invocation", "another-invocation"),
        ("profile_sha256", "0" * 64),
    ):
        report.write_json(proof_path, {**proof, field: invalid})
        with pytest.raises(AssertionError):
            report.verify_candidate()
    report.write_json(proof_path, proof)
    report.verify_candidate()


@pytest.mark.parametrize(
    "keys, original, replacement, location",
    [
        (("ingestion", "measurement_points"), 2216, 2216.0, "ingestion.measurement_points"),
        (
            ("responses", "product-max", "units", 0, "factor_numerator"),
            1,
            True,
            "responses.product-max.units[0].factor_numerator",
        ),
        (("ingestion", "measurement_points"), 2216, 2217, "ingestion.measurement_points"),
    ],
    ids=["integer-to-float", "integer-to-boolean", "numeric-drift"],
)
def test_candidate_verification_rejects_what_comparison_rejects(
    monkeypatch, tmp_path, keys, original, replacement, location
):
    import json
    import re

    from tests.scientific_regression import coverage, report
    from tests.scientific_regression.profile import FIXTURES

    monkeypatch.setenv("SCIENTIFIC_REGRESSION_OUTPUT", str(tmp_path / "reports"))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_CANDIDATE", str(tmp_path / "candidates"))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "candidate-types")
    directory = report.prepare()
    monkeypatch.setattr(coverage, "check_case", lambda case, actual: None)
    cases = {case.key: case for case in load_profile().cases}
    for key, case in cases.items():
        report.compare(case, json.loads((FIXTURES / f"{key}.json").read_text()), {}, {})
    report.write_json(
        directory / "pipeline-perturbation.proof.json",
        {**report.invocation_manifest(), "status": "detected"},
    )
    (directory / "pipeline-perturbation.diff.md").write_text("Perturbation detected")
    report.verify_candidate()

    case = cases["quality-1001_clean"]
    candidate_path = tmp_path / "candidates/candidate-types" / f"{case.key}.json"
    changed = json.loads(candidate_path.read_text())
    target = changed
    for key in keys[:-1]:
        target = target[key]
    assert target[keys[-1]] == original
    target[keys[-1]] = replacement
    report.write_json(candidate_path, changed)

    reported = re.escape(f"{case.key}: ") + ".* at " + re.escape(f"{location};")
    with pytest.raises(AssertionError, match=reported):
        report.verify_candidate()
    with pytest.raises(AssertionError, match=reported):
        report.compare(case, changed, {}, {})


def test_completion_error_marks_an_already_compared_case_failed(monkeypatch, tmp_path):
    import json

    from tests.scientific_regression import report
    from tests.scientific_regression.profile import FIXTURES

    monkeypatch.setenv("SCIENTIFIC_REGRESSION_OUTPUT", str(tmp_path))
    monkeypatch.setenv("SCIENTIFIC_REGRESSION_INVOCATION", "completion-error")
    monkeypatch.delenv("SCIENTIFIC_REGRESSION_CANDIDATE", raising=False)
    directory = report.prepare()
    case = next(case for case in load_profile().cases if case.key == "quality-1001_clean")
    actual = json.loads((FIXTURES / f"{case.key}.json").read_text())
    report.compare(case, actual, {}, {})
    error = ValueError("candidate destination invalid")
    report.record_failure(case, "comparison", error, actual, {"complete": []})
    metadata = json.loads((directory / f"{case.key}.metadata.json").read_text())
    assert metadata["status"] == "failed" and not metadata["comparison_complete"]
    assert metadata["error_type"] == "ValueError" and metadata["error"] == str(error)
    assert "No scientific changes" in (directory / f"{case.key}.diff.md").read_text()
    assert "Report completion failure" in (directory / f"{case.key}.diff.md").read_text()
    assert (directory / f"{case.key}.inputs.json").is_file()


def test_optional_rate_science_stays_absent_only_for_legacy_records():
    from app.schemas.retained_inputs import RetainedManifestContext, RetainedScalarResult
    from tests.scientific_regression.records import science_fields

    for model, extension in [(RetainedManifestContext, "rate"), (RetainedScalarResult, "fit")]:
        legacy = {key: None for key in CLASSIFICATION[model]["science"].split() if key != extension}
        assert science_fields(model, legacy) == legacy
        recorded = {**legacy, extension: {"recorded": "scientific evidence"}}
        assert science_fields(model, recorded) == recorded
        missing = dict(legacy)
        missing.pop(next(iter(missing)))
        with pytest.raises(KeyError):
            science_fields(model, missing)


def test_rate_sentinels_have_independent_three_point_arithmetic():
    from decimal import Decimal, localcontext
    from fractions import Fraction

    # The supplied binary64 logarithms are rounded from independently computed decimals.
    with localcontext() as context:
        context.prec = 150
        log_two = float(Decimal(2).ln())
        log_eight = float(Decimal(8).ln())
    assert log_two.hex() == "0x1.62e42fefa39efp-1"
    assert log_eight.hex() == "0x1.0a2b23f3bab73p+1"
    a, b = Fraction(log_two), Fraction(log_eight)
    assert float((5 * b - a) / 14).hex() == "0x1.62e42fefa39efp-1"
    assert float((5 * b - a) ** 2 / (28 * (a * a + b * b - a * b))).hex() == "0x1.0000000000000p+0"
    assert Fraction(4, 3) / Fraction(14, 3) == Fraction(2, 7)
    assert Fraction(4, 3) ** 2 / (Fraction(14, 3) * Fraction(2, 3)) == Fraction(4, 7)
    # Three points leave one degree of freedom: variance = RSS / Sxx, RSS = Syy - Sxy^2 / Sxx.
    # Linear: (2/3 - 8/21) / (14/3) = 3/49. Log: RSS = (3a - b)^2 / 14, variance 3(3a - b)^2 / 196.
    assert (Fraction(2, 3) - Fraction(4, 3) ** 2 / Fraction(14, 3)) / Fraction(14, 3) == Fraction(
        3, 49
    )
    gap = abs(3 * a - b)
    with localcontext() as context:
        context.prec = 150
        root_three = Decimal(3).sqrt()
        linear_error = float(root_three / 7)
        log_error = float(Decimal(gap.numerator) / Decimal(gap.denominator) * root_three / 14)
    assert (linear_error.hex(), log_error.hex()) == (LINEAR_ERROR, LOG_ERROR)
    # Residuals at times 0, 1, 3 are proportional to (2, -3, 1): (-6 - 3) / (4 + 9 + 1).
    for fit, values in (("linear", (1, 2, 2)), ("log_linear", (1, 2, 8))):
        evidence = _evaluated_rate(fit, values)
        assert (
            evidence.standard_error.hex() == {"linear": LINEAR_ERROR, "log_linear": LOG_ERROR}[fit]
        )
        assert evidence.residual_autocorrelation == -9 / 14
        assert evidence.degrees_of_freedom == 1 and evidence.standard_error_reason is None


def _evaluated_rate(fit, values):
    from app.services.scientific_methods import evaluate
    from tests.test_scientific_methods import _input, _rate_spec, _timed

    return evaluate(_rate_spec(fit), _input(_timed(zip((0, 1, 3), values, strict=True)))).fit
