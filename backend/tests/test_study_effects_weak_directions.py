"""Small departures from a response in a nearly collinear model."""

from itertools import product

import pytest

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

pytestmark = pytest.mark.reference


def _fit(names, rows, model="main_effects"):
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
    )
    assert isinstance(result, StudyEffects)
    return result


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


def test_ordinary_exact_trend_needs_no_rational_residual_solve(monkeypatch):
    def unexpected(*_):
        raise AssertionError("refit would invert a Gram matrix for every omitted term")

    monkeypatch.setattr(refinement.BoundaryTest, "solution", unexpected)
    rows = [(point, 3 * point[0] + 10) for point in product((1, 2, 4, 5), repeat=3)]
    fit = _fit("ABC", rows, model="full_quadratic")
    assert fit.residual_sum_of_squares == 0
    assert [term.factors for term in fit.terms if term.resolved] == [("A",)]
