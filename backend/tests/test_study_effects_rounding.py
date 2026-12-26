"""Exact responses and small represented differences at different origins."""

import math
from decimal import Decimal, localcontext
from itertools import product

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.services.effects.fit import refinement
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import fit_effects_design, fit_study_effects
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.outliers import OutlierTest
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign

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


@pytest.mark.parametrize(
    "step, noise, statistic, detected",
    [(2.0**-536, 1.0, 18.5761, True), (2.0**-537, 1.1, 15.35214876033058, False)],
)
def test_a_subnormal_mean_square_keeps_the_same_term_and_contrast(step, noise, statistic, detected):
    # With two units per level the standard error is the noise and F is the squared t ratio.
    result = _two_groups([-noise * step, noise * step, 4.31 * step, 4.31 * step])
    (term,) = result.terms
    (effect,) = result.effects
    assert result.residual_sd / step == pytest.approx(noise, rel=1e-14)
    assert term.f_statistic == pytest.approx(statistic, rel=1e-14)
    assert term.resolved is effect.resolved is detected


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


def test_deleting_a_row_from_a_direct_fit_uses_the_retained_rows():
    x = np.array([[1.0, 0.0], [1.0, 0.0], [1.0, 1.0], [1.0, 1.0], [1.0, 1.0]])
    fit = EffectsOLS(x, np.array([1.0, 3.0, 9.0, 9.0, 100.0]), log_scale=False, test_level=0.05)
    rss, sd, _ = fit.deleted_error(4)
    assert (rss, sd) == pytest.approx((2, 1))


def _split_plot(readings, factors=("A", "B"), *, subplots=2, scale=Scale.RAW) -> StudyEffects:
    """Fit two whole plots per `A` level, each holding all `B` levels in turn."""
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": str(i // (2 * subplots)), "B": str(i % subplots)},
            [float(value)],
            True,
            whole_plot_label=str(i // subplots),
        )
        for i, value in enumerate(readings)
    ]
    result = fit_study_effects(
        units,
        factors,
        scale,
        model="two_factor_interactions",
        test_level=0.05,
        power=0.8,
        factor_strata={"A": "whole_plot", "B": "sub_plot"},
    )
    assert isinstance(result, StudyEffects)
    return result


def test_equal_log_ratios_have_no_subplot_error():
    result = _split_plot(
        [
            0.700000063,
            2.100000189,
            0.700000063,
            2.100000189,
            0.699999944,
            2.099999832,
            0.699999965,
            2.099999895,
        ],
        scale=Scale.LOG,
    )
    assert result.residual_sum_of_squares == 0
    b = next(e for e in result.effects if e.factor == "B")
    assert b.standard_error == 0
    assert b.estimate == pytest.approx(3)


def test_subplot_contrasts_average_canceling_interactions_in_thirds():
    result = _split_plot(
        [
            5.5,
            1.1,
            3.3,
            6.3,
            1.9,
            4.1,
            1.6,
            3.8,
            6.0,
            1.5,
            3.7,
            5.9,
            3.9,
            6.1,
            1.7,
            4.2,
            6.4,
            2.0,
        ],
        subplots=3,
    )
    effects = [e for e in result.effects if e.factor == "B"]
    assert len(effects) == 3
    assert all(e.standard_error == 0 and e.estimate == 0 and not e.resolved for e in effects)
    assert next(t for t in result.terms if t.factors == ("A", "B")).resolved


@pytest.mark.parametrize("offset", [0, 2**40])
def test_split_plot_uncertainty_stays_in_each_stratum(offset):
    result = _split_plot([offset + v for v in (10, 12, 11, 14, 15, 16, 13, 15)])
    assert result.whole_plot_error is not None
    assert result.whole_plot_error.sum_of_squares == pytest.approx(4.5)
    assert result.residual_sum_of_squares == pytest.approx(0.5)
    assert [t.f_statistic for t in result.terms] == pytest.approx([8, 32, 2])
    assert [e.standard_error for e in result.effects] == pytest.approx([1.0606601718, 0.3535533906])


@pytest.mark.parametrize("factors", [("A", "B"), ("B", "A")])
@pytest.mark.parametrize(
    "readings, exact, noisy, standard_error, threshold, detectable",
    [
        ((0, 2, 2, 0, 0, 2, 2, 0), "A", "B", 2**0.5, 6.08486981, 7.99524119),
        ((10, 12, 11, 13, 13, 15, 15, 17), "B", "A", 1.25**0.5, 4.81051191, 6.32079315),
    ],
)
def test_zero_error_in_one_stratum_leaves_the_other_its_detectable_effect(
    readings, exact, noisy, standard_error, threshold, detectable, factors
):
    effects = {effect.factor: effect for effect in _split_plot(readings, factors).effects}
    assert (effects[exact].standard_error, effects[exact].detectable_effect) == (0, 0)
    effect = effects[noisy]
    assert effect.standard_error == pytest.approx(standard_error)
    assert effect.resolution_threshold == pytest.approx(threshold)
    assert effect.detectable_effect == pytest.approx(detectable)


@pytest.mark.parametrize("factors", [("A", "B"), ("B", "A")])
@pytest.mark.parametrize("step", [0, 1])
@pytest.mark.parametrize(
    "factor, offset, tenths, raised, difference",
    [
        # Equal plot totals: `A` moves by half a step when one of its two readings does.
        ("A", 3000, (1, 2, 2, 1, 3, 0, 3, 0), (5, 7), 0.05),
        # `B` differences of +3 and -3 tenths cancel over the `A` levels.
        ("B", 10**6, (1, 4, 11, 14, 6, 3, 16, 13), (1, 3, 5, 7), 0.1),
    ],
)
def test_a_zero_error_stratum_detects_one_recorded_step_but_not_decimal_conversion(
    factor, offset, tenths, raised, difference, step, factors
):
    readings = [
        Decimal(offset) + Decimal(tenth + step * (i in raised)) / 10
        for i, tenth in enumerate(tenths)
    ]
    result = _split_plot(readings, factors)
    effect = next(e for e in result.effects if e.factor == factor)
    term = next(t for t in result.terms if t.factors == (factor,))
    assert {e.standard_error == 0 for e in result.effects} == {True, False}
    assert effect.standard_error == 0
    assert effect.estimate == pytest.approx(step * difference, rel=1e-6, abs=0)
    assert effect.resolved is term.resolved is bool(step)


def test_a_zero_error_stratum_ignores_projection_noise_beside_a_large_effect():
    # Readings of both signs skip the decimal check, leaving only the threshold.
    result = _split_plot([-9999.2, 9999.3, -9999.2, 9999.3, -10000, 10000.1, -9999.8, 9999.9])
    a, b = result.effects
    assert (a.estimate, a.standard_error, a.resolved) == (0, 0, False)
    assert b.estimate == pytest.approx(19999.2)
    assert b.standard_error > 0
    assert b.resolved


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
    solve = refinement.solve_triangular

    def perturb_slope(matrix, rhs):
        monkeypatch.setattr(refinement, "solve_triangular", solve)
        coefficients = solve(matrix, rhs)
        coefficients[1] += error
        return coefficients

    monkeypatch.setattr(refinement, "solve_triangular", perturb_slope)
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


@pytest.mark.parametrize("control", [0.0, -3.0, 0.3])
@pytest.mark.parametrize("last, detected", [(2095.0, False), (2095.1, True)])
def test_one_low_reading_does_not_turn_decimal_rounding_into_an_interaction(
    control, last, detected
):
    cells = {("1", "1"): 2097.8, ("1", "2"): 2098.6, ("2", "2"): 2095.8, ("2", "1"): last}
    readings = [("treated", b, c, value) for (b, c), value in cells.items() for _ in range(4)]
    units = [
        StudyUnit(f"{i:02d}", None, {"A": a, "B": b, "C": c}, [value], True)
        for i, (a, b, c, value) in enumerate([*readings, ("none", "1", "1", control)])
    ]
    result = fit_study_effects(
        units,
        ["A", "B", "C"],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="two_factor_interactions",
        interaction_factors=["B", "C"],
    )
    assert isinstance(result, StudyEffects)
    interaction = next(term for term in result.terms if term.factors == ("B", "C"))
    assert result.residual_sum_of_squares == 0
    assert (interaction.sum_of_squares > 0, interaction.resolved) == (detected, detected)


def test_equal_whole_plot_means_have_no_effect_beside_readings_of_both_signs():
    plots = ((-9999.1, 9999.3), (-9999.1, 9999.3), (-9999.3, 9999.5), (-9999.9, 10000.1))
    units = [
        StudyUnit(
            f"{plot}{b}", None, {"A": str(plot // 2), "B": str(b)}, [value], True,
            whole_plot_label=str(plot),
        )
        for plot, pair in enumerate(plots)
        for b, value in enumerate(pair)
    ]  # fmt: skip
    result = fit_study_effects(
        units,
        ["A", "B"],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        factor_strata={"A": "whole_plot", "B": "sub_plot"},
    )
    assert isinstance(result, StudyEffects)
    whole = next(term for term in result.terms if term.factors == ("A",))
    assert (whole.sum_of_squares, whole.p_value, whole.resolved) == (0, 1, False)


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


@pytest.mark.parametrize(
    "scale, readings",
    [
        (Scale.RAW, (10.1, 10.2, 10.3, 0)),
        (Scale.RAW, (10.1, 10.2, 10.3, -1)),
        (Scale.LOG, (200, 400, 800, 1600, 3200, 0.5)),
    ],
)
def test_deleting_an_outlier_recomputes_the_origin_from_the_supplied_readings(scale, readings):
    units = [StudyUnit(str(i), None, {"x": str(i)}, [], True) for i in range(len(readings))]
    design = StudyEffectsDesign(units, ("x",), "main_effects", numeric_factors=("x",))
    result = fit_effects_design(
        design,
        [[value] for value in readings],
        scale,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=("x",),
    )
    assert isinstance(result, StudyEffects)
    assert result.outlier_test == "exact_fit_without_one_unit"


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
