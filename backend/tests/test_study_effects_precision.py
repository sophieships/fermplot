"""Independent least-squares checks for Effects estimates, uncertainty and support."""

import math
from decimal import Decimal

import numpy as np
import pytest

from app.services.effects.fit import EffectsOLS, Scale, StudyEffects, StudyUnit, fit_study_effects
from app.services.effects.fit.design import EffectsDesign, coded_value
from app.services.effects.fit.ols import unsupported_term
from app.services.effects.fit.predictions import SettingEvaluation
from scripts.effects_reference.designs import Design, factorial, monomial_columns
from tests.high_precision_ols import fit_high_precision_ols
from tests.test_study_effects_reference import FIXTURES, _fit, _fixture

pytestmark = pytest.mark.reference


def _assert_training_leverage(fit, matrix):
    u, _, _ = np.linalg.svd(matrix, full_matrices=False)
    np.testing.assert_allclose(
        fit.leverage, (u**2).sum(axis=1), rtol=0, atol=1e-12, err_msg="training leverage"
    )


@pytest.mark.parametrize("name", sorted(path.stem for path in FIXTURES.glob("*.json")))
def test_ols_on_independently_coded_reference_designs(name):
    fixture = _fixture(name)
    units = sorted(fixture["inputs"]["units"], key=lambda unit: unit["id"])
    values = np.array([unit["response"] for unit in units if unit["response"] is not None])
    if fixture["inputs"].get("scale") == "log":
        values = np.log(values)
    for key, model in fixture["inputs"]["models"].items():
        expected = fixture["expected"][key]
        design = Design(fixture["inputs"], model)
        x = monomial_columns(design.coded, design.terms.values())
        ends = [columns[-1] + 1 for _, columns in design.groups.values()]
        unsupported = unsupported_term(x, ends)
        if "refusal" in expected:
            assert unsupported is not None, key
            if "term" in expected:
                assert list(design.groups)[unsupported] == expected["term"], key
            continue
        assert unsupported is None, key
        fit = EffectsOLS(x, values, log_scale=design.log_scale, test_level=design.level)
        assert fit.df == expected["df"], key
        assert fit.rss == pytest.approx(expected["rss"], rel=1e-9, abs=1e-12), key
        assert fit.sd == pytest.approx(expected["s"], rel=1e-9, abs=1e-12), key
        coefficients = [expected["coefficients"][term] for term in design.terms]
        np.testing.assert_allclose(fit.beta, coefficients, rtol=1e-9, atol=1e-12, err_msg=key)
        errors = [expected["coefficient_se"][term] for term in design.terms]
        observed = [fit.estimate(row)[1] for row in np.eye(x.shape[1])]
        np.testing.assert_allclose(observed, errors, rtol=1e-9, atol=1e-12, err_msg=key)
        _assert_training_leverage(fit, x)


def test_misassigned_leverage_is_detected_even_when_the_trace_is_correct():
    x = np.column_stack((np.ones(4), np.arange(4)))
    fit = EffectsOLS(x, np.array([2.0, 3.0, 6.0, 7.0]), log_scale=False, test_level=0.05)
    _assert_training_leverage(fit, x)
    fit.leverage[[0, 1]] = fit.leverage[[1, 0]]
    with pytest.raises(AssertionError, match="training leverage"):
        _assert_training_leverage(fit, x)


def _assert_contrast(fit, reference, row):
    estimate, se = fit.estimate(row)
    expected = reference.estimate(row.tolist())
    variance = reference.covariance(row.tolist(), row.tolist())
    assert estimate == pytest.approx(expected, rel=1e-10, abs=2e-12), "contrast estimate"
    assert se == pytest.approx(reference.sd * math.sqrt(variance), rel=1e-10), "contrast SE"
    assert fit.prediction_leverage(row) == pytest.approx(variance, rel=1e-10), "leverage"


@pytest.mark.parametrize("slope", [0.0, 1.0])
def test_contrast_detects_slope_error_beside_a_large_intercept(slope, monkeypatch):
    x = np.array([[1, -1], [1, -1], [1, 1], [1, 1]], float)
    y = 1000 + slope * x[:, 1] + [-1, 1, -1, 1]
    reference = fit_high_precision_ols(x.tolist(), y.tolist())
    fit = EffectsOLS(x, y, log_scale=False, test_level=0.05)
    difference = np.array([0.0, 2.0])
    _assert_contrast(fit, reference, difference)

    estimate = fit.estimate

    def biased_slope(row):
        value, se = estimate(row)
        return value + 1e-6 * row[1], se

    monkeypatch.setattr(fit, "estimate", biased_slope)
    with pytest.raises(AssertionError, match="contrast estimate"):
        _assert_contrast(fit, reference, difference)


@pytest.mark.parametrize("noise", [0, 1])
def test_covariance_fault_preserving_every_training_leverage_is_detected(noise):
    x = np.array([[1, 0], [1, 0], [0, 1e10], [0, 1e10]], float)
    y = noise * np.arange(4.0)
    fit = EffectsOLS(x, y, log_scale=False, test_level=0.05)
    reference = fit_high_precision_ols(x.tolist(), y.tolist())
    query = np.array([1.0, 1e10])
    _assert_contrast(fit, reference, query)

    # Preserve both row norms while introducing a correlation of 0.8.
    fit.r_inv[:] = np.array([[0.6, 0.8], [0.0, 1e-10]]) / math.sqrt(2)
    for row in x:
        _assert_contrast(fit, reference, row)
    with pytest.raises(AssertionError, match="contrast SE" if noise else "leverage"):
        _assert_contrast(fit, reference, query)


def test_numeric_coding_preserves_estimability_for_large_factor_values():
    x = np.array([[1, 1e14 + i] for i in range(3)])
    reference = fit_high_precision_ols(x.tolist(), [1, 2, 3])
    query = [1, 1e14 + 0.5]
    assert reference.estimate(query) == 1.5
    assert reference.covariance(query, query) == pytest.approx(11 / 24)
    planned = [(None, (str(10**14 + i),)) for i in range(3)]
    design = EffectsDesign(planned, ("X",), ("X",))
    rows = np.array([design.row({0: level}) for _, (level,) in planned])
    fit = EffectsOLS(rows, np.array([1, 2, 3], float), log_scale=False, test_level=0.05)
    coding = design.coding["X"]
    assert coding.kind == "numeric"
    point = coded_value(coding, Decimal("100000000000000.5"))
    row = design.row({0: point})
    assert fit.estimate(row)[0] == pytest.approx(reference.estimate(query))
    assert fit.prediction_leverage(row) == pytest.approx(reference.covariance(query, query))


def _assert_r_prediction(predictor):
    result = predictor.predict({"A": 0.125, "B": -0.25, "C": 0.5}, runs=4)
    assert result["estimate"] == pytest.approx(5.512876953125, abs=1e-12)
    assert result["support"]["leverage"] == pytest.approx(0.2890065511067706, abs=1e-12)
    assert result["confidence"] == pytest.approx((5.433567674164003, 5.592186232085995), abs=1e-11)
    assert result["prediction"] == pytest.approx(
        (5.404567296327013, 5.621186609922985), abs=1e-11
    ), "four-run prediction"
    assert result["one_sided"] == pytest.approx((5.381580872476804, 5.644173033773193), abs=1e-11)


def test_box_behnken_fit_and_prediction_match_r(monkeypatch):
    """R 4.4.2, fixture F with each factor coded to [-1, 1].

    lm(y ~ A + B + C + I(A*B) + I(A*C) + I(B*C) + I(A^2) + I(B^2) + I(C^2))
    predict.lm at (1/8, -1/4, 1/2) with interval="confidence", interval="prediction"
    and weights=4, and interval="prediction" with level=0.90 for one-sided 95% bounds.
    """
    result = _fit(_fixture("F")["inputs"], model="full_quadratic", numeric=True, authored=True)
    assert result.predictor is not None
    fit = result.predictor.fit
    assert fit.beta == pytest.approx(
        [
            5.368,
            0.809625,
            0.742,
            0.643625,
            -0.0365,
            0.12225,
            0.0105,
            -0.382375,
            -0.456625,
            -0.262375,
        ],
        abs=1e-12,
    )
    assert fit.leverage == pytest.approx([0.75] * 12 + [1 / 3] * 3, abs=1e-12)
    assert result.residual_df == 5
    assert result.residual_sd == pytest.approx(0.05739033019594839, abs=1e-12)
    assert result.residual_sum_of_squares == pytest.approx(0.01646824999999993, abs=1e-12)
    _assert_r_prediction(result.predictor)

    def mean_only(evaluation, runs):
        return evaluation.bounds(evaluation.fit.critical * evaluation.error)

    monkeypatch.setattr(SettingEvaluation, "prediction_bounds", mean_only)
    with pytest.raises(AssertionError, match="four-run prediction"):
        _assert_r_prediction(result.predictor)


@pytest.mark.parametrize("lost", [None, *range(8)])
def test_factorial_detectable_effect_inverts_r_power_with_and_without_a_lost_run(lost):
    """R 4.4.2, two-sided pt tails at ±qt(.975, df) with ncp=1/se.

    se = sqrt(solve(crossprod(X))[2,2]) for a unit-noise main-effects model.
    The high-minus-low effect is twice the coefficient in ±1 coding.
    """
    se, power = (
        (0.3535533905932738, 0.5716094577009482)
        if lost is None
        else (0.39528470752104744, 0.4152524743831978)
    )
    names = ("A", "B", "C")
    units = [
        StudyUnit(
            str(i),
            None,
            dict(zip(names, map(str, point), strict=True)),
            [None if i == lost else float(point.prod())],
            True,
        )
        for i, point in enumerate(factorial(3))
    ]
    result = fit_study_effects(
        units,
        names,
        Scale.RAW,
        test_level=0.05,
        power=power,
        model="main_effects",
        declared_numeric=names,
    )
    assert isinstance(result, StudyEffects), result
    effect = next(item for item in result.effects if item.factor == "A")
    assert effect.standard_error is not None
    assert effect.standard_error / result.residual_sd == pytest.approx(2 * se, abs=1e-12)
    assert effect.detectable_effect is not None
    assert effect.detectable_effect / result.residual_sd == pytest.approx(2, abs=1e-9)
