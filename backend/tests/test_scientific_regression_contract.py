"""Focused scientific inventory, identity and change-detector contracts."""

from uuid import uuid4

import pytest

from tests.scientific_regression.profile import load_profile, validate_profile
from tests.scientific_regression.records import CLASSIFICATION, Identities, check_classification


def test_frozen_profile_is_present_unique_and_hash_pinned():
    profile = load_profile()
    with pytest.raises(ValueError, match="duplicate scientific case"):
        validate_profile(profile.model_copy(update={"cases": profile.cases * 2}))
    case = profile.cases[0]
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
    actual["ingestion"]["measurements"] += 1
    with pytest.raises(AssertionError, match="ingestion.measurements"):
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
