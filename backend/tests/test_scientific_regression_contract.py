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
