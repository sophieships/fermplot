"""Canonical classes that depend on rounding the entered numeric levels."""

import math
import random
from fractions import Fraction
from itertools import product

import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit import Scale
from app.services.effects.fit import level_sensitivity as module
from app.services.effects.fit.canonical import canonical_analysis
from app.services.effects.fit.level_sensitivity import EnteredFit
from app.services.effects.fit.optimum import search_optima
from tests.test_study_effects_level_sensitivity import _fit, _report

pytestmark = pytest.mark.reference

AXIS = (-1, 0, 1)
TOP = 200_000


def _codes(top):
    """Return the exact codes of the levels 0, 1 and top."""
    return [Fraction(-1), Fraction(2, top) - 1, Fraction(1)]


def _curvature(codes, squares, means):
    """Fit 1, x and x² through three means by Cramer's rule and return the last coefficient."""
    (x, u), (q, v), (y, w) = (
        (values[1] - values[0], values[2] - values[0]) for values in (codes, squares, means)
    )
    return (y * u - w * x) / (q * u - v * x)


def _curvatures(top, means):
    """Return the curvature in A on the stored rows and on the entered levels."""
    exact = _codes(top)
    stored = [float(code) for code in exact]
    return (
        _curvature(list(map(Fraction, stored)), [Fraction(code * code) for code in stored], means),
        _curvature(exact, [code * code for code in exact], means),
    )


def _grid(top, response=lambda a, b: a + b * b):
    return [((a, b), float(response(a, b))) for a, b in product((0, 1, top), AXIS)]


def _means(rows, position=0):
    """Average the readings at each level of one factor."""
    levels = sorted({levels[position] for levels, _ in rows})
    return [
        sum(Fraction(value) for levels, value in rows if levels[position] == level) / 3
        for level in levels
    ]


def _fitted(rows, names="AB", **options):
    return _fit(names, rows, model="full_quadratic", **options)


def _classes(result):
    analysis = _report(result)["canonical_analysis"]
    assert ("entered_classification" in analysis) == (
        result.canonical_analysis.entered_classification is not None
    )
    return analysis["classification"], analysis.get("entered_classification")


def _entered(selection, result, *, beta=None, floor=None):
    """Repeat the analysis of a fit with other coefficients or another response tolerance."""
    fit = result.predictor.fit
    return canonical_analysis(
        selection.design,
        fit.beta if beta is None else beta,
        [cell.levels for cell in result.cells],
        floor=fit.floor if floor is None else floor,
        entered=EnteredFit(selection.design, selection.cells, fit),
    )


@pytest.mark.parametrize("top, reported", [(TOP, "saddle"), (300_000, "minimum")])
@pytest.mark.parametrize("scale", [1.0, 2.0**450, 2.0**-450])
def test_a_ridge_hidden_by_a_rounded_level_is_labelled(top, reported, scale):
    # The readings are A + B², so A has no curvature on its entered levels.
    selection, result = _fitted(_grid(top, lambda a, b: scale * (a + b * b)))
    stored, entered = _curvatures(top, [0, 1, top])
    assert entered == 0
    assert _classes(result) == (reported, "ridge")
    analysis = result.canonical_analysis
    assert analysis.eigenvalues == pytest.approx([scale * float(stored), scale], rel=1e-6)
    [surface] = analysis.surfaces
    a, b = surface.stationary_point
    assert not a.in_range and b.in_range
    assert a.coded == pytest.approx(-(top / 2) / (2 * float(stored)), rel=1e-6)
    # No term or comparison depends on the rounding.
    assert result.level_sensitivity == (((), None, True))


@pytest.mark.parametrize("top", [2, 3, 1000, 10_000, 100_000])
def test_a_ridge_on_both_sets_of_levels_is_not_labelled(top):
    _, result = _fitted(_grid(top))
    assert _classes(result) == ("ridge", None)


def test_replicates_and_a_block_keep_the_label():
    rows = [
        (levels, value + 8 * block + noise)
        for block, noise in product((0, 1), (-1, 1))
        for levels, value in _grid(TOP)
    ]
    _, result = _fitted(rows, blocks=["x"] * 18 + ["y"] * 18)
    assert result.residual_sd > 0
    assert _classes(result) == ("saddle", "ridge")


def test_a_log_response_is_checked_on_its_analysis_scale():
    rows = [(levels, math.exp(y)) for levels, y in _grid(TOP, lambda a, b: a / 1000 + b * b / 100)]
    _, result = _fitted(rows, scale=Scale.LOG)
    assert _classes(result) == ("saddle", "ridge")


@pytest.mark.parametrize("sign, curved", [(1, "minimum"), (-1, "saddle")])
def test_curvature_is_compared_in_coded_units(sign, curved):
    # In the integer units of the exact solution this curvature is 10¹⁰ times smaller.
    code = dict(zip((0, 1, TOP), _codes(TOP), strict=True))
    rows = _grid(TOP, lambda a, b: a + sign * code[a] ** 2 / 1000 + b * b)
    _, result = _fitted(rows)
    assert _classes(result) == (curved, None)


def test_curvature_canceled_by_a_rounded_level_is_labelled():
    code = dict(zip((0, 1, TOP), _codes(TOP), strict=True))
    curvature = -_curvatures(TOP, [0, 1, TOP])[0]
    _, result = _fitted(_grid(TOP, lambda a, b: a + curvature * code[a] ** 2 + b * b))
    assert _classes(result) == ("ridge", "minimum")


@pytest.mark.parametrize("steep", ["M", "Z"])
def test_renaming_a_category_keeps_the_label(steep):
    # B's curvature is at most 10⁻⁹ of the slope in the steep category, but not of the slope in N.
    slopes = {steep: 100, "N": 1}
    rows = [
        ((a, b, name), slope * a + b * b / 1000)
        for name, slope in slopes.items()
        for a, b in product((0, 1, TOP), AXIS)
    ]
    selection, result = _fitted(rows, "ABD", numeric="AB")
    assert selection.design.variables[2][0] == min(slopes)
    assert _classes(result) == ("saddle", "ridge")


@pytest.mark.parametrize("steep", ["M", "Z"])
def test_exact_levels_need_no_label_beside_a_steep_category(steep):
    rows = [
        ((a, b, name), slope * a + a * a + b * b)
        for name, slope in ((steep, 2.0**30), ("N", 2.0**29))
        for a, b in product(AXIS, AXIS)
    ]
    _, result = _fitted(rows, "ABD", numeric="AB")
    assert _classes(result) == ("minimum", None)


def _two_slopes(steep, large, small, curve):
    rows = [
        ((a, b, name), slope * a + curve(a, b))
        for name, slope in ((steep, large), ("N", small))
        for a, b in product(AXIS, AXIS)
    ]
    return _fitted(rows, "ABD", numeric="AB")[1]


@pytest.mark.parametrize("steep", ["M", "Z"])
def test_a_nearly_erased_slope_does_not_move_the_ridge_cutoff(steep):
    result = _two_slopes(steep, 2**34, 10**9 - 2**-21, lambda a, b: a * a + b * b)
    assert _classes(result) == ("minimum", None)


@pytest.mark.parametrize("steep", ["M", "Z"])
def test_a_stationary_point_just_outside_the_range_stays_outside(steep):
    result = _two_slopes(steep, 2**34, 2**-5 + 2**-20, lambda a, b: -a * a / 64 - b * b)
    surfaces = result.canonical_analysis.surfaces
    point = next(s.stationary_point for s in surfaces if s.levels == ["N"])
    assert point[0].coded == 1.000030517578125
    assert not point[0].in_range


@pytest.mark.parametrize("steep", ["M", "Z"])
def test_the_supported_maximum_keeps_a_tiny_gain_in_a_flatter_category(steep):
    result = _two_slopes(steep, 1_000_000_001, 2, lambda a, b: -a * a - b * b / 1024 + b / 1048576)
    p = result.predictor
    found = search_optima(
        p.design, p.fit, p.settings, model="full_quadratic", objective=ResponseObjective.MAXIMIZE
    )
    choice = found[("N",)]
    assert choice is not None
    assert choice["coded"]["B"] == pytest.approx(0.00048828125, abs=1e-12)
    assert choice["prediction"]["estimate"] > 1


def test_a_class_that_depends_on_rounding_the_readings_is_not_labelled():
    # The recorded decimals have no curvature in A on the entered levels. Their binary64 values
    # do, with the other sign than on the stored rows.
    top = 300_000
    rows = _grid(top, lambda a, b: Fraction("20000.1") + Fraction("1.3") * a + b * b)
    _, result = _fitted(rows)
    fit = result.predictor.fit
    stored, entered = _curvatures(top, _means(rows))
    assert stored > fit.floor and entered < -fit.floor
    assert fit.means.conversion is not None
    assert _classes(result) == ("minimum", None)


@pytest.mark.parametrize("change, expected", [(-1e-3, "minimum"), (0, None), (1e-3, "ridge")])
def test_a_class_within_rounding_of_a_tolerance_is_not_labelled(change, expected):
    # The entered curvature lies on the response tolerance, and the stored one is below −1.2 times it.
    code = dict(zip((0, 1, TOP), _codes(TOP), strict=True))
    rows = _grid(TOP, lambda a, b: a + code[a] ** 2 / 10**7 + b * b)
    _, entered = _curvatures(TOP, _means(rows))
    selection, result = _fitted(rows)
    analysis = _entered(selection, result, floor=float(entered) * (1 + change))
    assert analysis.classification == "saddle"
    assert analysis.entered_classification == expected


def test_a_difference_from_the_exact_stored_fit_is_not_blamed_on_the_levels():
    selection, result = _fitted(_grid(TOP))
    index = selection.design.columns(selection.design.terms.index((0, 0)))
    beta = result.predictor.fit.beta.copy()
    beta[index] = 1e-3
    analysis = _entered(selection, result, beta=beta)
    assert analysis.classification == "minimum"
    assert analysis.entered_classification is None


def test_work_beyond_the_limits_leaves_the_class_unlabelled(monkeypatch):
    for name, enough, short in (("_SETTINGS", 9, 8), ("_GRAM_BITS", 120_000, 1000)):
        monkeypatch.setattr(module, name, enough)
        assert _classes(_fitted(_grid(TOP))[1]) == ("saddle", "ridge")
        monkeypatch.setattr(module, name, short)
        assert _classes(_fitted(_grid(TOP))[1]) == ("saddle", None)
        monkeypatch.setattr(module, name, enough)


def test_the_entered_levels_are_solved_at_most_once(monkeypatch):
    solved = []
    solve = module.entered_boundary

    def record(*args):
        solved.append(args)
        return solve(*args)

    monkeypatch.setattr(module, "entered_boundary", record)
    _, result = _fitted(_grid(TOP))
    assert _classes(result) == ("saddle", "ridge")
    assert len(solved) == 1
    # Codes of -1/3 are rounded, but no rounding can reach these curvatures or decisions.
    solved.clear()
    rng = random.Random(7)
    rows = [
        ((a, b), 5 * a - a * a - 3 * b * b + rng.gauss(0, 0.01))
        for a, b in product((0, 1, 3), AXIS)
        for _ in range(2)
    ]
    selection, result = _fitted(rows)
    assert selection.design.has_rounded_terms
    assert _classes(result) == ("maximum", None)
    assert not solved


def test_labels_agree_with_exact_curvature():
    # The surface has no interaction, so its eigenvalues are the curvatures in A and in B.
    rng = random.Random(20)
    labelled = 0

    def classify(a, b, slope, floor):
        weak, strong = sorted((abs(a), b))
        if weak <= max(floor, strong / 10**9) or strong <= slope / 10**9:
            return "ridge"
        return "minimum" if a > 0 else "saddle"

    for _ in range(150):
        top = rng.choice((10, 1000, 100_000, 200_000, 300_000, 400_000)) + rng.randint(0, 9)
        code = dict(zip((0, 1, top), _codes(top), strict=True))
        curvature = Fraction(rng.choice((0, 0, 1, -1, 3))) / 10 ** rng.randint(5, 8)
        rows = _grid(top, lambda a, b, code=code, c=curvature: a + c * code[a] ** 2 + b * b)
        _, result = _fitted(rows)
        fit = result.predictor.fit
        low, middle, high = _means(rows, position=1)
        before, after = (
            classify(value, (low + high) / 2 - middle, Fraction(top, 2), Fraction(fit.floor))
            for value in _curvatures(top, _means(rows))
        )
        labelled += before != after
        assert _classes(result) == (before, None if after == before else after)
    assert labelled >= 20
