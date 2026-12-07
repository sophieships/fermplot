"""Check Effects predictions against the independent reference calculations."""

import pytest

from app.services import study_effects
from app.services.study_effects_predictions import block_spread, limit_verdict, predict_setting
from tests.test_study_effects_reference import _fit, _fixture


@pytest.fixture
def predictor(monkeypatch):
    fitted_margins = study_effects.fitted_margins

    def from_fixture(name, model, *, numeric=True):
        fixture = _fixture(name)
        fitted = []

        def record_fit(design, ols, *args, **kwargs):
            fitted.append((design, ols))
            return fitted_margins(design, ols, *args, **kwargs)

        monkeypatch.setattr(study_effects, "fitted_margins", record_fit)
        result = _fit(
            fixture["inputs"],
            model={"main": "main_effects", "quadratic": "full_quadratic"}[model],
            numeric=numeric,
            authored=True,
        )
        (fit,) = fitted
        used = {unit.unit_id for unit in result.units}
        settings = [
            (point.block, tuple(point.levels))
            for point in result.design_points
            if point.unit_id in used
        ]
        return (*fit, settings), result.factors, fixture["expected"][model]

    return from_fixture


def _assert_prediction(actual, reference):
    assert actual["estimate"] == pytest.approx(reference["estimate"], rel=1e-9)
    for bounds in ("confidence", "prediction", "one_sided"):
        assert actual[bounds] == pytest.approx(reference[bounds], rel=1e-9)
    observed = actual["support"]
    support = reference["support"]
    assert observed["leverage"] == pytest.approx(support["leverage"], rel=1e-9)
    assert observed["max_leverage"] == pytest.approx(support["max_leverage"], rel=1e-9)
    assert observed["status"] == support["status"]
    assert observed.get("factors", ()) == tuple(support.get("factors", ()))
    assert observed.get("message") == support.get("message")


@pytest.mark.core
@pytest.mark.parametrize(
    ("name", "model", "probe", "coded", "block", "runs"),
    [
        ("F", "quadratic", 0, (1, 1, 1), None, 1),
        ("F", "quadratic", 1, (1, 1, 0), None, 1),
        (
            "F",
            "quadratic",
            3,
            (0.8846153846153846, 0.6388888888888888, 0.9583333333333334),
            None,
            3,
        ),
        ("C12", "main", 0, (1, 1, 1, 1, 1, 1), None, 1),
        ("C12", "main", 1, (0, 0, 0, 0, 0, 0), None, 1),
        ("Lost-corner", "main", 0, (1, 1), None, 1),
        ("E2", "quadratic", 2, (0, 0), "late", 1),
        ("E3", "quadratic", 0, (1.4142135623730951, 0), None, 1),
        ("K", "quadratic", 0, (1, 1, 1), None, 1),
    ],
)
def test_predictions_match_reference_probes(predictor, name, model, probe, coded, block, runs):
    fit, factors, expected = predictor(name, model)
    result = predict_setting(*fit, dict(zip(factors, coded, strict=True)), block=block, runs=runs)

    _assert_prediction(result, expected["probes"][probe])


def test_equal_block_weights_and_limit_bounds_for_unequal_block_sizes(predictor):
    fit, _, expected = predictor("E2", "quadratic")
    result = predict_setting(*fit, {"A": 0, "B": 0})

    _assert_prediction(result, expected["cells"][0])
    for name, limits in (
        ("maximum_4.9", {"upper": 4.9}),
        ("maximum_5.2", {"upper": 5.2}),
        ("maximum_5.3", {"upper": 5.3}),
        ("minimum_4.9", {"lower": 4.9}),
        ("minimum_5.0", {"lower": 5.0}),
        ("minimum_5.3", {"lower": 5.3}),
        ("range_4.9_to_5.3", {"lower": 4.9, "upper": 5.3}),
        ("range_5.0_to_5.3", {"lower": 5.0, "upper": 5.3}),
        ("range_5.3_to_5.8", {"lower": 5.3, "upper": 5.8}),
    ):
        verdict = limit_verdict(result, **limits)
        reference = expected["limits"][name]
        assert verdict["verdict"] == reference["verdict"], name
        assert verdict["bounds"] == pytest.approx(reference["bounds"], rel=1e-9), name


def test_block_spread_reports_response_units_and_noise_multiple(predictor):
    (design, fit, _), _, _ = predictor("E2", "quadratic")
    spread = block_spread(design, fit)

    assert spread is not None
    assert spread["difference"] == pytest.approx(0.8166, abs=5e-5)
    assert spread["residual_sd_multiple"] == pytest.approx(13.3, abs=0.05)


def test_log_block_spread_reports_a_ratio_and_noise_multiple(predictor):
    """Q3 has a log block contrast of 0.2248842075 and residual SD of 0.1033492086.

    Exponentiating the contrast gives 1.252177715. Dividing by the SD gives 2.175964486.
    """
    (design, fit, _), _, _ = predictor("Q3", "main")
    spread = block_spread(design, fit)

    assert spread is not None
    assert spread["ratio"] == pytest.approx(1.252177715, abs=1e-9)
    assert spread["residual_sd_multiple"] == pytest.approx(2.175964486, abs=1e-9)


def test_planned_axial_level_counts_toward_the_tested_range(predictor):
    fit, _, expected = predictor("E2", "quadratic")
    result = predict_setting(*fit, {"A": "3.78847763108502350", "B": "0.35"})
    _assert_prediction(result, expected["probes"][0])


def test_support_names_the_factors_in_a_missing_categorical_combination(predictor):
    fit, _, _ = predictor("Lost-corner", "main", numeric=False)
    support = predict_setting(*fit, {"A": "34", "B": "7.0"})["support"]

    assert support["status"] == "outside_range"
    assert support["factors"] == ("A", "B")


@pytest.mark.parametrize(("near", "status"), [(0.9e-9, "tested"), (1.1e-9, "untested")])
def test_tested_support_uses_coded_distance(predictor, near, status):
    fit, _, _ = predictor("F", "quadratic")

    assert predict_setting(*fit, {"A": 1, "B": 1, "C": near})["support"]["status"] == status


@pytest.mark.parametrize(
    ("bounds", "verdict"), [((1.1, 2.1), "unknown"), ((1.3, 1.9), "pass"), ((2.05, 2.35), "fail")]
)
def test_acetate_upper_limit_uses_the_one_sided_bounds(predictor, bounds, verdict):
    fit, _, _ = predictor("E2", "quadratic")
    acetate = predict_setting(*fit, {"A": 0, "B": 0})
    acetate["one_sided"] = bounds
    result = limit_verdict(acetate, upper=2)

    assert result["verdict"] == verdict
    assert result["bounds"] == bounds


def test_range_limits_use_strict_pass_and_inclusive_fail_boundaries(predictor):
    fit, _, _ = predictor("E2", "quadratic")
    result = predict_setting(*fit, {"A": 0, "B": 0})
    low, high = result["prediction"]

    assert limit_verdict(result, lower=low, upper=6)["verdict"] == "unknown"
    assert limit_verdict(result, lower=4, upper=high)["verdict"] == "unknown"
    assert limit_verdict(result, lower=high, upper=6)["verdict"] == "fail"
    assert limit_verdict(result, lower=4, upper=low)["verdict"] == "fail"
