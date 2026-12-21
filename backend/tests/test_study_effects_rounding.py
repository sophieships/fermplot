"""Exact responses and small represented differences at different origins."""

import math
from decimal import Decimal, localcontext
from itertools import product

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services.effects.fit import ols
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import fit_study_effects
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.outliers import OutlierTest
from app.services.effects.fit.result import Scale, StudyEffects

pytestmark = pytest.mark.reference

LEVELS = {"A": ("lo", "hi"), "B": ("x", "y", "z")}


def _fit(value, scale=Scale.RAW) -> StudyEffects:
    units = [
        StudyUnit(
            f"{block}-{a}-{b}-{copy}", block, {"A": a, "B": b}, [value(block, a, b, copy)], True
        )
        for block, a, b, copy in product("12", LEVELS["A"], LEVELS["B"], range(2))
    ]
    result = fit_study_effects(units, ("A", "B"), scale, test_level=0.05, power=0.80)
    assert isinstance(result, StudyEffects), result
    return result


@pytest.mark.parametrize("scale", list(Scale))
def test_a_constant_response_has_no_effect_and_no_term(scale):
    result = _fit(lambda *unit: 3.3, scale)

    assert result.residual_sum_of_squares == 0
    assert result.residual_sd == 0
    assert [(term.sum_of_squares, term.f_statistic, term.p_value) for term in result.terms] == [
        (0, 0, 1)
    ] * 4
    assert not any(term.resolved for term in result.terms)
    null = 1 if scale is Scale.LOG else 0
    assert {(effect.estimate, effect.low, effect.high) for effect in result.effects} == {
        (null, null, null)
    }
    assert not any(effect.resolved for effect in result.effects)
    assert result.outlier_test == "zero_residual_sum_of_squares"


def test_an_exact_fit_keeps_its_real_terms_and_drops_the_rounding():
    def value(block, a, b, copy):
        return 7.1 + 0.3 * LEVELS["A"].index(a) + 0.7 * (block == "2")

    result = _fit(value)

    terms = {term.factors: term for term in result.terms}
    assert result.residual_sum_of_squares == 0
    assert terms[()].f_statistic == terms[("A",)].f_statistic == float("inf")
    assert terms[()].resolved and terms[("A",)].resolved
    assert (terms[("B",)].sum_of_squares, terms[("B",)].f_statistic) == (0, 0)
    assert (terms[("A", "B")].sum_of_squares, terms[("A", "B")].f_statistic) == (0, 0)
    effects = {(effect.factor, effect.level): effect for effect in result.effects}
    assert effects[("A", "lo")].estimate == pytest.approx(-0.3)
    assert effects[("A", "lo")].resolved
    assert effects[(None, "2")].estimate == pytest.approx(0.7)
    assert [effects[("B", level)].estimate for level in ("y", "z")] == [0, 0]
    assert not any(effects[("B", level)].resolved for level in ("y", "z"))


def test_a_small_real_residual_is_kept():
    result = _fit(lambda block, a, b, copy: 5.0 + (a == "hi") + 2**-50 * copy)

    assert result.residual_sum_of_squares == pytest.approx(4.733165431326071e-30, rel=1e-12, abs=0)
    assert result.fit_checks.pure_error.sum_of_squares == pytest.approx(
        4.733165431326071e-30, rel=1e-12, abs=0
    )
    assert isinstance(result.outlier_test, OutlierTest)


@pytest.mark.parametrize("value", [0.1, 2.0, 3.3, 7.77, 12.5, 1234.5678])
def test_identical_values_fit_exactly_on_any_arithmetic(value):
    units = [
        StudyUnit(str(index), None, {"Dose": "1" if index < 2 else "2"}, [value], True)
        for index in range(4)
    ]

    result = fit_study_effects(units, ("Dose",), Scale.RAW, test_level=0.05, power=0.80)

    assert isinstance(result, StudyEffects), result
    (term,) = result.terms
    assert (result.residual_sum_of_squares, term.sum_of_squares, term.f_statistic) == (0, 0, 0)
    assert not term.resolved
    assert _fit(lambda *unit: value).residual_sum_of_squares == 0


def _two_groups(values, scale=Scale.RAW):
    units = [StudyUnit(str(i), None, {"x": str(i // 2)}, [v], True) for i, v in enumerate(values)]
    result = fit_study_effects(
        units, ["x"], scale, test_level=0.05, power=0.8, declared_numeric=["x"]
    )
    assert isinstance(result, StudyEffects)
    return result


@pytest.mark.parametrize("offset", [0, 1000, 2**39, 2**40, -(2**40)])
def test_two_group_uncertainty_and_detection_survive_a_change_of_origin(offset):
    result = _two_groups([offset + v for v in (0.0, 2.0, 2.0, 4.0)])
    (effect,) = result.effects
    (term,) = result.terms

    assert result.residual_sum_of_squares == pytest.approx(4)
    assert result.fit_checks.pure_error.sum_of_squares == pytest.approx(4)
    assert result.residual_sd == pytest.approx(1.4142135623730951)
    assert (term.f_statistic, term.p_value) == pytest.approx((2, 0.2928932188134525))
    assert not term.resolved and not effect.resolved
    assert (effect.estimate, effect.low, effect.high) == pytest.approx(
        (2, -4.08486984459331, 8.08486984459331), rel=1e-12
    )
    assert [unit.standardised_residual for unit in result.units] == pytest.approx([-1, 1, -1, 1])


@given(
    steps=st.lists(st.integers(-128, 128), min_size=4, max_size=4),
    exponent=st.integers(-80, 80),
)
@settings(max_examples=50, deadline=None, derandomize=True)
def test_representable_steps_match_two_sample_arithmetic(steps, exponent):
    offset = 2.0**exponent
    step = math.ulp(offset)
    result = _two_groups([offset + v * step for v in steps])
    a, b, c, d = steps
    rss = ((a - b) ** 2 + (c - d) ** 2) / 2
    difference = (c + d - a - b) / 2
    (effect,) = result.effects
    assert result.residual_sum_of_squares / step**2 == pytest.approx(rss, rel=1e-12)
    assert effect.estimate / step == pytest.approx(difference, abs=1e-12)
    assert effect.standard_error / step == pytest.approx(math.sqrt(rss / 2), rel=1e-12)
    assert effect.resolved is (abs(difference) > 4.302652729696142 * math.sqrt(rss / 2))


@pytest.mark.parametrize("multiplier", [1, 8, 2**100])
def test_log_variation_against_decimal_logs_and_student_t_with_two_df(multiplier):
    values = [multiplier * (1 + v * 2**-39) for v in (-1, 1, 1, 3)]
    result = _two_groups(values, Scale.LOG)
    (effect,) = result.effects
    with localcontext() as context:
        context.prec = 60
        a, b, c, d = (Decimal.from_float(v).ln() for v in values)
        estimate = (c + d - a - b) / 2
        sd = ((a - b) ** 2 + (c - d) ** 2).sqrt() / 2
        probability = Decimal("0.95")
        width = sd * probability * (2 / (1 - probability**2)).sqrt()
        interval = (float((estimate - width).exp()), float((estimate + width).exp()))
    assert result.residual_sd == pytest.approx(float(sd), rel=1e-13, abs=0)
    assert (effect.low, effect.high) == pytest.approx(interval, abs=2e-16)
    assert not effect.resolved and not result.terms[0].resolved


@pytest.mark.parametrize("offset", [0, 2**40])
def test_grouped_block_adjustment_keeps_unit_weights(offset):
    rows = [
        ("1", "X", [2, 4]),
        ("1", "X", [6]),
        ("1", "Y", [9]),
        ("2", "X", [11]),
        ("2", "Y", [13]),
        ("2", "Y", [16]),
        ("2", "Y", [19]),
    ]
    units = [
        StudyUnit(str(i), block, {"x": level}, [float(offset + v) for v in values], True)
        for i, (block, level, values) in enumerate(rows)
    ]
    result = fit_study_effects(units, ["x"], Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(result, StudyEffects)
    (effect,) = [item for item in result.effects if item.factor == "x"]
    assert result.residual_sum_of_squares == pytest.approx(384 / 17)
    assert (effect.estimate, effect.standard_error) == pytest.approx((81 / 17, 1.996537))
    assert not effect.resolved


def test_group_means_can_differ_by_less_than_one_step_at_the_reported_level():
    units = [
        StudyUnit(str(i), None, {"x": str(i // 2)}, [2.0**52, 2.0**52 + i], True) for i in range(4)
    ]
    result = fit_study_effects(units, ["x"], Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(result, StudyEffects)
    assert result.residual_sum_of_squares == pytest.approx(0.25)
    assert result.effects[0].estimate == pytest.approx(1)


def test_weighted_rows_do_not_imply_a_unit_intercept():
    x = np.array([[1.0, -1.0], [2.0, -2.0], [1.0, 1.0], [2.0, 2.0]])
    y = np.array([1.0, 6.0, 3.0, 10.0])
    fit = EffectsOLS(x, y, log_scale=False, test_level=0.05)
    assert fit.estimate(np.array([0.0, 2.0]))[0] == pytest.approx(2)
    assert fit.estimate(np.array([1.0, 0.0]))[0] == pytest.approx(3.6)
    assert fit.rss == pytest.approx(6.4)


@pytest.mark.parametrize("offset", [0, 2**40])
def test_split_plot_uncertainty_stays_in_each_stratum(offset):
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": str(i // 4), "B": str(i % 2)},
            [float(offset + v)],
            True,
            whole_plot_label=str(i // 2),
        )
        for i, v in enumerate((10, 12, 11, 14, 15, 16, 13, 15))
    ]
    result = fit_study_effects(
        units,
        ["A", "B"],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        factor_strata={"A": "whole_plot", "B": "sub_plot"},
    )
    assert isinstance(result, StudyEffects)
    assert result.whole_plot_error is not None
    assert result.whole_plot_error.sum_of_squares == pytest.approx(4.5)
    assert result.residual_sum_of_squares == pytest.approx(0.5)
    assert [t.f_statistic for t in result.terms] == pytest.approx([8, 32, 2])
    assert [e.standard_error for e in result.effects] == pytest.approx([1.0606601718, 0.3535533906])


@pytest.mark.parametrize("offset", [0, 2**40])
def test_small_contrast_between_two_large_effects_is_measured_in_its_own_units(offset):
    groups = [0.0, 2.0**40, 2.0**40 + 0.5]
    units = [
        StudyUnit(f"{i}-{j}", None, {"x": str(i)}, [offset + mean + noise], True)
        for i, mean in enumerate(groups)
        for j, noise in enumerate((-1, 1))
    ]
    result = fit_study_effects(units, ["x"], Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(result, StudyEffects)
    contrast = next(e for e in result.effects if (e.level, e.reference) == ("2", "1"))
    assert contrast.estimate == pytest.approx(0.5, abs=1e-12)
    assert contrast.standard_error == pytest.approx(1.4142135623730951, rel=1e-12)
    assert not contrast.resolved


def test_an_exact_tie_with_unequal_replication_does_not_trigger_detection():
    units = [
        StudyUnit(f"{i}-{j}", None, {"x": str(i)}, [value], True)
        for i, (size, value) in enumerate(((3, 2.0), (5, 2.0), (2, 45.0)))
        for j in range(size)
    ]
    result = fit_study_effects(units, ["x"], Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(result, StudyEffects)
    tie = next(e for e in result.effects if (e.level, e.reference) == ("1", "0"))
    assert (tie.estimate, tie.low, tie.high) == (0, 0, 0)
    assert not tie.resolved


def test_a_large_first_reading_cannot_erase_variation_in_another_group():
    result = _two_groups([2.0**40, 2.0**40, 0.0, 2.0**-30])
    assert result.residual_sum_of_squares == pytest.approx(2.0**-61, rel=1e-12, abs=0)
    assert result.fit_checks.pure_error.sum_of_squares == pytest.approx(2.0**-61, rel=1e-12, abs=0)


@pytest.mark.parametrize("unit", [1.0, 2.0**800])
def test_log_ratios_keep_variation_in_a_distant_group(unit):
    result = _two_groups([unit, unit, 4 * unit, 4 * unit * (1 + 2.0**-46)], Scale.LOG)
    assert result.residual_sd == pytest.approx(7.105427357601002e-15, rel=1e-12, abs=0)


@pytest.mark.parametrize("offset, error", [(1000, 1e-5), (2**40, 1e-3)])
def test_slope_error_in_the_initial_solve_does_not_reach_the_contrast(monkeypatch, offset, error):
    solve = ols.solve_triangular

    def perturb_slope(matrix, rhs):
        monkeypatch.setattr(ols, "solve_triangular", solve)
        coefficients = solve(matrix, rhs)
        coefficients[1] += error
        return coefficients

    monkeypatch.setattr(ols, "solve_triangular", perturb_slope)
    fit = _two_groups([offset + v for v in (0.0, 2.0, 2.0, 4.0)])
    (effect,) = fit.effects
    assert (effect.estimate, effect.low, effect.high) == pytest.approx(
        (2, -4.08486984459331, 8.08486984459331), rel=1e-12
    )


@pytest.mark.parametrize("model", ["main_effects", "two_factor_interactions"])
@pytest.mark.parametrize("offset", [0, 2, 6, 12, 1000, 10**9])
def test_additive_decimal_readings_have_no_interaction_or_residual(model, offset):
    low, mid, high = (float(f"{offset}.{digit}") for digit in (1, 2, 3))
    readings = ((0, 0, low), (0, 1, mid), (1, 0, mid), (1, 1, high))
    units = [
        StudyUnit(str(i), None, {"A": str(a), "B": str(b)}, [value], True)
        for i, (a, b, value) in enumerate(readings * 2)
    ]
    result = fit_study_effects(
        units, ["A", "B"], Scale.RAW, test_level=0.05, power=0.8, model=model
    )
    assert isinstance(result, StudyEffects)
    assert result.residual_sd == 0
    assert result.outlier_test == "zero_residual_sum_of_squares"
    if model == "two_factor_interactions":
        interaction = next(term for term in result.terms if term.factors == ("A", "B"))
        assert (interaction.sum_of_squares, interaction.f_statistic, interaction.resolved) == (
            0,
            0,
            False,
        )


def test_equal_decimal_margins_in_an_exact_interaction_fit():
    values = (1000000000.1, 1000000000.3, 1000000000.2, 1000000000.2)
    units = [
        StudyUnit(str(i), None, {"A": str(i % 4 // 2), "B": str(i % 2)}, [v], True)
        for i, v in enumerate(values * 2)
    ]
    result = fit_study_effects(
        units, ["A", "B"], Scale.RAW, test_level=0.05, power=0.8, model="two_factor_interactions"
    )
    assert isinstance(result, StudyEffects)
    effect = next(item for item in result.effects if item.factor == "A")
    assert effect.estimate == 0 and not effect.resolved
    assert [term.factors for term in result.terms if term.resolved] == [("B",), ("A", "B")]


@pytest.mark.parametrize("offset", [0, 2**40])
def test_a_represented_interaction_survives_a_shift_even_at_one_step(offset):
    values = (0.0, 0.25, 0.25, 0.5 + 2**-12)
    units = [
        StudyUnit(str(i), None, {"A": str(i % 4 // 2), "B": str(i % 2)}, [offset + v], True)
        for i, v in enumerate(values * 2)
    ]
    fit = fit_study_effects(
        units, ["A", "B"], Scale.RAW, test_level=0.05, power=0.8, model="two_factor_interactions"
    )
    assert isinstance(fit, StudyEffects)
    interaction = next(term for term in fit.terms if term.factors == ("A", "B"))
    assert interaction.sum_of_squares == pytest.approx(2**-25, rel=1e-12, abs=0)
    assert interaction.resolved


@pytest.mark.parametrize("gap", [1e-5, 1e-11])
@pytest.mark.parametrize("error", [0, 1])
def test_nearly_collinear_numeric_fit_recognizes_exact_responses_and_deleted_fits(gap, error):
    points = [
        (-1, -1),
        (-0.5, -0.5 + gap),
        (0, 0),
        (0.5, 0.5),
        (1, 1),
        (-0.5, -0.5),
        (0.5, 0.5 - gap),
    ]
    units = [
        StudyUnit(str(i), None, {"A": str(a), "B": str(b)}, [5 + 3 * a + error * (i == 2)], True)
        for i, (a, b) in enumerate(points)
    ]
    result = fit_study_effects(
        units,
        ["A", "B"],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric=["A", "B"],
    )
    assert isinstance(result, StudyEffects)
    if error:
        assert result.outlier_test == "exact_fit_without_one_unit"
        return
    assert result.residual_sd == 0
    assert result.terms[0].resolved and not result.terms[1].resolved
    contrasts = [effect for effect in result.effects if effect.factor == "B"]
    assert contrasts and all(effect.estimate == 0 and not effect.resolved for effect in contrasts)
    assert result.predictor is not None
    assert result.predictor.predict({"A": 1.0, "B": 1.0})["estimate"] == pytest.approx(8)


def test_distant_first_log_group_keeps_represented_differences_near_one():
    fit = _two_groups([1e-8, 1e-8, 1, 1 + 2**-50], Scale.LOG)
    assert fit.residual_sd == pytest.approx(4.440892098500624e-16, rel=1e-12, abs=0)


@pytest.mark.parametrize("low, high, single", [(2, 8, 4), (1, 9, 3)])
def test_equal_geometric_means_do_not_introduce_variation(low, high, single):
    units = [
        StudyUnit(str(i), None, {"A": str(i // 2)}, row, True)
        for i, row in enumerate(([low, high], [single], [single], [single]))
    ]
    fit = fit_study_effects(units, ["A"], Scale.LOG, test_level=0.05, power=0.8)
    assert isinstance(fit, StudyEffects)
    assert fit.residual_sd == 0
    assert fit.terms[0].sum_of_squares == 0
    assert not fit.effects[0].resolved
