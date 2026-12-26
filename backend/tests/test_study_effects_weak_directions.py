"""Small departures from a response in a nearly collinear model."""

import math
from itertools import product

import pytest

from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.services.effects.fit import (
    Refusal,
    Scale,
    StudyEffects,
    StudyEffectsDesign,
    StudyUnit,
    fit_effects_design,
    fit_study_effects,
    refinement,
)
from app.services.effects.fit.contrasts import EquivalenceContrast

pytestmark = pytest.mark.reference


def _fit(names, rows, model="main_effects", *, equivalence=()):
    units = [
        StudyUnit(str(i), None, dict(zip(names, map(str, levels), strict=True)), [value], True)
        for i, (levels, value) in enumerate(rows)
    ]
    design = StudyEffectsDesign(units, tuple(names), model, numeric_factors=tuple(names))
    result = fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=tuple(names),
        equivalence=equivalence,
    )
    assert isinstance(result, StudyEffects)
    return result


@pytest.mark.parametrize("factors", ["ABD", "ADB", "DAB"])
@pytest.mark.parametrize("order", [range(7), range(6, -1, -1), (6, 2, 3, 1, 5, 4, 0)])
def test_a_term_one_step_above_the_response_floor_survives_reordering(order, factors):
    # Squared projection length on the stored rows exceeds the squared floor by 1.55e-16 relative.
    levels = [
        (28, 29, 0),
        (21, 23, 1),
        (15, 17, 0),
        (23, 24, 0),
        (8, 9, 0),
        (15, 16, 0),
        (14, 14, 1),
    ]
    rows = [
        (tuple(row["ABD".index(name)] for name in factors), 2.0 * (row[1] - row[0]))
        for row in levels
    ]
    target = AnalysisPlanEquivalenceTarget.model_construct(
        level="1", reference_level="0", low=-5e-16, high=1, ratio_low=None, ratio_high=None
    )
    fit = _fit(
        factors,
        [rows[i] for i in order],
        equivalence=[EquivalenceContrast(target, "D", False)],
    )
    interval = fit.equivalence[0].result
    assert interval.low == pytest.approx(-6.344131569286609e-16, rel=1e-14, abs=0)
    assert interval.verdict == "not_shown_equivalent"
    term = next(t for t in fit.terms if t.factors == ("D",))
    assert term.sum_of_squares == pytest.approx(5.634720751578657e-31, rel=1e-14, abs=0)
    assert term.resolved


@pytest.mark.parametrize(
    "names, signal, statistic, probability, detected",
    [
        ("ABC", 2, 16, 0.01613008990009254, True),
        ("ABCDEF", 6, 36, 0.10513691342250683, False),
    ],
)
@pytest.mark.parametrize("reverse", [False, True])
def test_noise_beside_a_weak_direction_survives_refinement(
    names, signal, statistic, probability, detected, reverse
):
    # A and B span a and ap. The noise apc is orthogonal to every fitted column.
    rows = []
    for a, p, c in product((-1, 1), repeat=3):
        b = a if p < 0 else a * (1 - 2**-37)
        levels = (a, b, c, c * p, p, a * c)[: len(names)]
        rows.append((levels, a * p + 2**-48 * (signal * c + a * p * c)))
    result = _fit(names, rows[::-1] if reverse else rows)
    term = next(t for t in result.terms if t.factors == ("C",))
    effect = next(e for e in result.effects if e.factor == "C")
    assert result.residual_sum_of_squares == pytest.approx(2**-93, rel=1e-9, abs=0)
    assert term.f_statistic == pytest.approx(statistic, rel=1e-9)
    assert term.p_value == pytest.approx(probability, rel=1e-9)
    assert term.resolved is effect.resolved is detected


def test_a_main_effect_survives_a_large_interaction_and_collinear_nuisance_columns():
    rows = []
    for a, p, c in product((-1, 1), repeat=3):
        b = a if p < 0 else a * (1 - 2**-37)
        rows.append(((a, b, c), a * c + 2**-24 * c + 2**-32 * p * c))
    result = _fit("ABC", rows, "two_factor_interactions")
    term = next(t for t in result.terms if t.factors == ("C",))
    effect = next(e for e in result.effects if e.factor == "C")
    assert term.sum_of_squares == pytest.approx(2**-45, rel=1e-7, abs=0)
    assert term.f_statistic == pytest.approx(65536, rel=1e-7)
    assert term.p_value == pytest.approx(0.00248678334, rel=1e-7)
    assert term.resolved and effect.resolved


def test_quadratic_through_three_means_keeps_within_level_variation():
    rows = [
        ((level,), float(level == 1) + replicate * 2**-40)
        for level, replicate in product((0, 1, 10**11), (0, 1))
    ]
    result = _fit("A", rows, "full_quadratic")
    assert result.residual_sum_of_squares == pytest.approx(1.2407709188295415e-24, rel=1e-9, abs=0)


@pytest.mark.parametrize(
    "levels, readings",
    [
        ([(0, 4, 0), (0, 5, 0), (1, 0, 0), (1, 0, 1), (3, -8, 0)], [0, 1, 0, 0, 0]),
        ([(3, 4, 1), (4, 5, 1), (4, 4, 2), (0, 0, 2), (12, 13, 1), (0, 1, 2)], [2, 2, 0, 0, 2, 2]),
    ],
)
@pytest.mark.parametrize("change", [0, 2**-24, -(2**-24)])
def test_a_term_and_its_contrast_use_the_same_zero_error_floor(levels, readings, change):
    result = _fit(
        "ABD",
        [(point, value + point[2] * change) for point, value in zip(levels, readings, strict=True)],
    )
    term = next(t for t in result.terms if t.factors == ("D",))
    effect = next(e for e in result.effects if e.factor == "D")
    assert result.residual_sum_of_squares == 0
    assert term.resolved is effect.resolved is bool(change)
    assert term.p_value == (0 if change else 1)
    assert effect.estimate == pytest.approx(change, rel=1e-7, abs=0)


@pytest.mark.parametrize(
    "last, detected", [(11.999999999999998, False), (12.0, False), (12.000000000000002, True)]
)
def test_a_one_step_change_at_the_f_test_boundary(last, detected):
    units = [
        StudyUnit(str(i), None, {"A": level}, [value], True)
        for i, (level, value) in enumerate(zip("aaabc", (4, 5, 6, last, 8), strict=True))
    ]
    result = fit_study_effects(units, ("A",), Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(result, StudyEffects)
    (term,) = result.terms
    assert term.resolved is detected
    if last == 12:
        assert (term.sum_of_squares, term.f_statistic, term.p_value) == (38, 19, 0.05)


@pytest.mark.parametrize("factors", [("A", "B"), ("B", "A")])
def test_a_term_near_the_test_level_uses_its_own_columns(factors):
    rows = [
        ("0", "0", -1),
        ("0", "0", 1),
        ("0", "1", -1),
        ("1", "0", 3.9834824),
        ("1", "1", 2.9834824),
    ]
    units = [
        StudyUnit(str(i), None, {"A": a, "B": b}, [value], True)
        for i, (a, b, value) in enumerate(rows)
    ]
    result = fit_study_effects(
        units, factors, Scale.RAW, model="main_effects", test_level=0.05, power=0.8
    )
    assert isinstance(result, StudyEffects)
    term = next(t for t in result.terms if t.factors == ("A",))
    effect = next(e for e in result.effects if e.factor == "A")
    # Holding B fixed gives A difference 3.9834824 with weights 2/3 and 1/2, MSE 1.
    assert term.f_statistic == pytest.approx(18.51282070296139, rel=1e-13)
    assert term.p_value == pytest.approx(0.04999999952433509, abs=1e-15)
    assert term.resolved and effect.resolved


def test_a_one_degree_term_exactly_at_the_test_level_is_unresolved():
    result = _fit(
        "AB",
        [
            ((0, 0), -3),
            ((0, 1), 14),
            ((0, 0), 3),
            ((0, 1), 5),
            ((1, 1), -19),
        ],
    )
    term = next(t for t in result.terms if t.factors == ("A",))
    effect = next(e for e in result.effects if e.factor == "A")
    assert term.f_statistic == pytest.approx(18.512820512820515)
    assert term.p_value == 0.05
    assert not term.resolved and not effect.resolved
    assert effect.high == 0


@pytest.mark.parametrize("top", [10, 10**9])
def test_a_weak_subplot_direction_keeps_the_whole_plot_error(top):
    # The subplot offsets sum to zero. Whole plots at each A level vary by ±2⁻²⁰.
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": str(a), "C": str(c)},
            [2**-20 * (a + b) + b * {0: 8, 1: -8, top: 0}[c]],
            True,
            whole_plot_label=str(i // 3),
        )
        for i, (a, b, c) in enumerate(product((0, 1), (-1, 0, 1), (0, 1, top)))
    ]
    design = StudyEffectsDesign(
        units,
        ("A", "C"),
        "full_quadratic",
        numeric_factors=("C",),
        factor_strata={"A": "whole_plot", "C": "sub_plot"},
    )
    result = fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=("C",),
    )
    assert isinstance(result, StudyEffects)
    assert result.whole_plot_error is not None
    assert result.whole_plot_error.sum_of_squares == pytest.approx(
        1.0913936421275139e-11, rel=1e-7, abs=0
    )
    term = next(t for t in result.terms if t.factors == ("A",))
    effect = next(e for e in result.effects if e.factor == "A")
    assert term.f_statistic == pytest.approx(1.5, rel=1e-7)
    assert term.p_value == pytest.approx(0.2878641347266906, rel=1e-7)
    assert not term.resolved and not effect.resolved


@pytest.mark.parametrize("scale", [2.0**512, 2.0**-540])
def test_an_unrepresentable_sum_of_squares_withholds_the_fit(scale):
    units = [
        StudyUnit(str(i), None, {"A": str(i // 2)}, [value * scale], True)
        for i, value in enumerate((0, 2, 2, 4))
    ]
    result = fit_study_effects(units, ["A"], Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(result, Refusal)
    assert result.reason == "non_finite_response"


def test_a_term_too_small_to_report_withholds_the_fit_beside_a_large_interaction():
    units = [
        StudyUnit(str(i), None, {"A": str(i // 4), "B": str(i // 2 % 2)}, [value], True)
        for i, value in enumerate(
            (1e-140, 1e-140, -1e-140, -1e-140, -4e-162, 4e-162, 2e-162, 2e-162)
        )
    ]
    result = fit_study_effects(
        units, ["A", "B"], Scale.RAW, test_level=0.05, power=0.8, model="two_factor_interactions"
    )
    assert isinstance(result, Refusal)
    assert result.reason == "non_finite_response"


@pytest.mark.parametrize("step, offset", [(0.1, 0), (0.01, 0), (0.1, 10000)])
@pytest.mark.parametrize("grouped", [True, False])
def test_decimal_observations_at_the_f_boundary_remain_unresolved(step, offset, grouped):
    units = []
    for i, (level, value) in enumerate(zip("aaabc", (4, 5, 6, 12, 8), strict=True)):
        ticks = (value - 1, value + 1) if grouped else (value,)
        readings = [round(offset + k * step, 2) for k in ticks]
        units.append(StudyUnit(str(i), None, {"A": level}, readings, True))
    result = fit_study_effects(units, ("A",), Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(result, StudyEffects)
    (term,) = result.terms
    assert term.p_value == 0.05
    assert not term.resolved


@pytest.mark.parametrize("interaction", [10**5, 10**10, 10**14])
@pytest.mark.parametrize("shift", [-1, 0, 1])
def test_an_interaction_cannot_move_a_marginal_term_across_the_cutoff(interaction, shift):
    # The diagonal cells contribute RSS 2 + 50. The two A differences average
    # to 19 + shift and the variance of that average is 3/4 of the mean square.
    a = 19 + shift
    result = _fit(
        "AB",
        [
            ((0, 0), -1),
            ((0, 0), 1),
            ((0, 1), 0),
            ((1, 0), a + interaction),
            ((1, 1), a - interaction - 5),
            ((1, 1), a - interaction + 5),
        ],
        "two_factor_interactions",
    )
    term = next(t for t in result.terms if t.factors == ("A",))
    effect = next(e for e in result.effects if e.factor == "A")
    assert term.resolved is effect.resolved is (shift > 0)
    if not shift:
        assert term.p_value == 0.05
        assert (effect.low, effect.high) == pytest.approx((0, 38), abs=1e-12)
        assert effect.low == 0


@pytest.mark.parametrize(
    "order", [range(6), range(5, -1, -1), (0, 1, 3, 5, 2, 4), (4, 0, 5, 2, 1, 3)]
)
@pytest.mark.parametrize(
    "a, interaction", [(19 + 2**-8, 19e12 - 1), (19 - 2**-8, 19e12 - 1), (10, 15e12)]
)
def test_an_interaction_cannot_erase_a_marginal_term(a, interaction, order):
    # The projected length of A is within one part in 10⁴ of 10⁻¹² times the reduced residual,
    # or two thirds of it. The variance of the A difference is 3/4 of the mean square 26.
    rows = [
        ((0, 0), -1),
        ((0, 0), 1),
        ((0, 1), 0),
        ((1, 0), a + interaction),
        ((1, 1), a - interaction - 5),
        ((1, 1), a - interaction + 5),
    ]
    result = _fit("AB", [rows[i] for i in order], "two_factor_interactions")
    term = next(t for t in result.terms if t.factors == ("A",))
    effect = next(e for e in result.effects if e.factor == "A")
    f = a**2 / 19.5
    assert term.f_statistic == pytest.approx(f, rel=1e-12)
    # With two error degrees of freedom the Student tail is 1 − t / √(2 + t²).
    assert term.p_value == pytest.approx(1 - math.sqrt(f / (2 + f)), rel=1e-10)
    assert term.resolved is effect.resolved is (a > 19)
    assert effect.estimate == pytest.approx(a, rel=1e-14)


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize(
    "last, detected", [(-19.000000000000004, True), (-18.999999999999996, False)]
)
def test_one_step_beside_contact_keeps_the_interval_and_decision_together(reverse, last, detected):
    rows = [((0, 0), -3), ((0, 1), 14), ((0, 0), 3), ((0, 1), 5), ((1, 1), last)]
    result = _fit("AB", rows[::-1] if reverse else rows)
    term = next(t for t in result.terms if t.factors == ("A",))
    effect = next(e for e in result.effects if e.factor == "A")
    assert term.resolved is effect.resolved is detected
    assert (effect.high < 0) is detected
    assert effect.high != 0


@pytest.mark.parametrize(
    "reading, detected", [(22.007792174426893, True), (22.00779217442689, False)]
)
def test_one_degree_of_error_uses_the_same_cauchy_tail_for_the_term_and_effect(reading, detected):
    # 2 atan(√3 / reading) / π rounds below 0.05 in the first case and onto it in the second.
    result = _fit("A", [((0,), -1), ((0,), 1), ((1,), reading)])
    term, effect = result.terms[0], result.effects[0]
    assert term.resolved is effect.resolved is detected
    assert (effect.low > 0) is detected


def test_ordinary_exact_trend_needs_no_rational_residual_solve(monkeypatch):
    def unexpected(*_):
        raise AssertionError("refit would invert a Gram matrix for every omitted term")

    monkeypatch.setattr(refinement.BoundaryTest, "solution", unexpected)
    rows = [(point, 3 * point[0] + 10) for point in product((1, 2, 4, 5), repeat=3)]
    fit = _fit("ABC", rows, model="full_quadratic")
    assert fit.residual_sum_of_squares == 0
    assert [term.factors for term in fit.terms if term.resolved] == [("A",)]


@pytest.mark.parametrize(
    "reading, accepted", [(1.5717277847026285e-162, False), (1.5717277847026288e-162, True)]
)
def test_a_term_near_half_the_smallest_step_has_one_refusal_decision(reading, accepted):
    # The exact term sum of squares is reading squared.
    for sign in (-1, 1):
        units = [
            StudyUnit(str(i), None, {"A": str(i // 2)}, [value], True)
            for i, value in enumerate((sign * 1e-161, -sign * 1e-161, reading, reading))
        ]
        fit = fit_study_effects(units, ["A"], Scale.RAW, test_level=0.05, power=0.8)
        if accepted:
            assert isinstance(fit, StudyEffects)
            assert fit.terms[0].sum_of_squares == 5e-324
        else:
            assert isinstance(fit, Refusal)
            assert fit.reason == "non_finite_response"


@pytest.mark.parametrize(
    "noise, accepted", [(1.5717277847026285e-162, False), (1.5717277847026288e-162, True)]
)
def test_a_residual_mean_square_at_the_smallest_step_uses_the_unit_readings(noise, accepted):
    # The residual sum rounds to 5e-324 in both cases. Only the larger mean square can be reported.
    for sign in (-1, 1):
        units = [
            StudyUnit(str(i), None, {"A": str(i // 2)}, [value], True)
            for i, value in enumerate((sign * noise, -sign * noise, 1e-160, 1e-160))
        ]
        result = fit_study_effects(units, ["A"], Scale.RAW, test_level=0.05, power=0.8)
        if accepted:
            assert isinstance(result, StudyEffects)
            assert result.residual_sum_of_squares == 5e-324
            assert result.residual_sd == 1.5717277847026288e-162
            assert result.fit_checks.pure_error.sum_of_squares == 5e-324
        else:
            assert isinstance(result, Refusal)
            assert result.reason == "non_finite_response"
