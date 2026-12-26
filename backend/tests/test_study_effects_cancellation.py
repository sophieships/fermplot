"""Marginal means and contrasts whose large readings cancel, against exact arithmetic.

Every expected value is planted or comes from a rational fit in another coding.
"""

import math
from decimal import Decimal, localcontext
from itertools import permutations, product

import pytest

from app.core.response_objective import ResponseObjective
from app.core.study_levels import FactorStratum
from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.services.effects.fit.contrasts import ComparisonPlan, EquivalenceContrast
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import fit_effects_design
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign

pytestmark = pytest.mark.reference


def _fit(
    rows,
    plots=None,
    *,
    model="two_factor_interactions",
    numeric=(),
    scale=Scale.RAW,
    bounds=None,
    **plan,
):
    """Fit ``(levels, reading)`` rows. ``bounds`` declares each factor's equivalence target."""
    names = "ABCD"[: len(rows[0][0])]
    units = [
        StudyUnit(
            f"{i:03}",
            None,
            dict(zip(names, levels, strict=True)),
            [float(reading)],
            True,
            whole_plot_label=plots[i] if plots else None,
        )
        for i, (levels, reading) in enumerate(rows)
    ]
    strata: dict[str, FactorStratum] | None = (
        {"A": "whole_plot", "B": "sub_plot"} if plots else None
    )
    design = StudyEffectsDesign(units, names, model, numeric_factors=numeric, factor_strata=strata)
    targets = [
        EquivalenceContrast(
            AnalysisPlanEquivalenceTarget.model_construct(
                level=level,
                reference_level=reference,
                low=low if scale == Scale.RAW else None,
                high=high if scale == Scale.RAW else None,
                ratio_low=low if scale == Scale.LOG else None,
                ratio_high=high if scale == Scale.LOG else None,
            ),
            factor,
            False,
        )
        for factor, (level, reference, low, high) in (bounds or {}).items()
    ]
    result = fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        scale,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=numeric,
        equivalence=targets,
        comparisons=ComparisonPlan(**plan),
    )
    assert isinstance(result, StudyEffects), result
    return result


def _margins(fit, factor):
    return {m.level: (m.low, m.estimate, m.high) for m in fit.margins if m.factor == factor}


@pytest.mark.parametrize("order", ["0011", "0101", "0110", "1001", "1010", "1100"])
@pytest.mark.parametrize("exponent", [60, 160, 515])
def test_a_tiny_replicate_difference_survives_any_row_order(order, exponent):
    deviation = 2.0**-exponent
    small = iter((deviation, -deviation))
    # A 1/16 difference keeps F finite even when the residual variance is subnormal.
    fit = _fit(
        [((level,), next(small) if level == "0" else 1 / 16) for level in order],
        model="main_effects",
    )
    assert fit.residual_sum_of_squares == 2 * deviation**2


def test_repeated_settings_retain_a_small_positive_residual_beyond_256_rows():
    delta = 2.0**-480
    rows = [(("0",), delta), (("0",), -delta)] + [(("1",), 1.0)] * 255
    for ordered in (rows, rows[::-1]):
        fit = _fit(ordered, model="main_effects")
        assert fit.residual_sum_of_squares == 2.0**-959


@pytest.mark.parametrize("split", [False, True])
def test_a_wide_interaction_keeps_the_residual_and_equivalence_in_both_orders(split):
    rows, plots = [], []
    for a, replicate, b in product(range(19), range(2), (0, 1, 5)):
        reading = {0: (-1) ** replicate / 8, 1: 0.25}.get(a, 2.0**160)
        rows.append(((f"{a:02}", str(b)), reading))
        plots.append(f"{a:02}-{replicate}")
    for step in (1, -1):
        fit = _fit(
            rows[::step],
            plots[::step] if split else None,
            numeric=("B",),
            bounds={"A": ("01", "00", -1, 1)},
            controls={"A": "00"},
        )
        # Only the six readings at A00 vary, each by one eighth.
        rss = fit.whole_plot_error.sum_of_squares if split else fit.residual_sum_of_squares
        assert rss == pytest.approx(0.09375, rel=1e-14)
        result = fit.equivalence[0].result
        assert result.estimate == pytest.approx(0.25, rel=1e-14)
        assert result.verdict == "equivalent"


@pytest.mark.parametrize("last", [False, True])
def test_a_large_level_does_not_move_the_intercept(last):
    rows = [(("0",), 3e40), (("0",), 5e40), (("1",), 1e90), (("1",), 1e90)]
    fit = _fit(rows[::-1] if last else rows, model="main_effects")
    assert fit.residual_sum_of_squares == pytest.approx(2e80, rel=1e-12)
    assert _margins(fit, "A")["0"][1] == 4e40
    assert fit.predictor.fit.beta[0] == pytest.approx(4e40, rel=1e-12)


@pytest.mark.parametrize("exponent", [54, 200, 500])
def test_large_cells_do_not_hide_the_error_of_a_stratum(exponent):
    for order in permutations((2.0**exponent, 0.0, 1.0)):
        rows, plots = [], []
        for a, large in enumerate(order):
            for plot, deviation in enumerate((0.5, -0.5)):
                rows += [((str(a), "0"), deviation), ((str(a), "1"), large)]
                plots += [f"{a}{plot}"] * 2
        fit = _fit(rows, plots)
        assert fit.residual_sum_of_squares == pytest.approx(0.75, rel=1e-12)
        assert fit.whole_plot_error.sum_of_squares == pytest.approx(0.75, rel=1e-12)


def test_a_split_plot_endpoint_on_its_bound_is_not_equivalent():
    """Two error degrees of freedom give t(0.95) = 0.9 √(2 / 0.19) in closed form."""
    readings = {("0", 1): (3, 5), ("0", 2): (6, 7), ("1", 1): (6, 9), ("1", 2): (9, 11)}
    rows = [((a, str(b)), y) for (a, _), pair in readings.items() for b, y in enumerate(pair)]
    plots = [f"{a}{plot}" for a, plot in readings for _ in range(2)]
    with localcontext(prec=50):
        t = Decimal("0.9") * (2 / Decimal("0.19")).sqrt()
        # The changes 2, 1, 3 and 2 within plots leave a residual sum of squares of 1/2.
        upper = float(2 + t * (Decimal("0.5") / 2 / 2).sqrt())
    for bound, verdict in (
        (upper, "not_shown_equivalent"),
        (math.nextafter(upper, 9), "equivalent"),
    ):
        fit = _fit(rows, plots, bounds={"B": ("1", "0", -1, bound)})
        assert (fit.equivalence[0].result.high, fit.equivalence[0].result.verdict) == (
            upper,
            verdict,
        )


@pytest.mark.parametrize("mean, detected", [(2.375, False), (2.5, True)])
def test_a_third_of_two_huge_cell_means_leaves_no_trace_in_a_contrast(mean, detected):
    """Two parts per weight hold about 107 bits, so K / 3 − K / 3 leaves a rest at K = 2¹⁰⁶."""
    cells = {("0", "0"): 2.0**106, ("0", "1"): -(2.0**106), ("1", "2"): mean}
    rows = [
        ((a, b), cells.get((a, b), 0.0) + (d if (a, b) == ("1", "0") else 0))
        for a, b, d in product("01", "012", (-1, 1))
    ]
    # RSS = 2 on six degrees of freedom, so the squared standard error is 1/9.
    width = 2.4469118511449692 / 3
    for ordered in (rows, rows[::-1], rows[1::2] + rows[::2]):
        fit = _fit(ordered)
        effect = next(e for e in fit.effects if e.factor == "A")
        assert effect.estimate == mean / 3
        assert (effect.low, effect.high) == pytest.approx(
            (mean / 3 - width, mean / 3 + width), abs=1e-13
        )
        assert effect.resolved is next(t for t in fit.terms if t.factors == ("A",)).resolved
        assert effect.resolved is detected


@pytest.mark.parametrize("scale", list(Scale))
def test_a_nearly_unidentified_slope_does_not_reverse_a_pointwise_decision(scale):
    # Separate lines. At the common average of the six levels, the raw difference
    # has SE 1.0292042145426192 with three residual degrees of freedom.
    rows = [
        (("a", "-1"), 0),
        (("a", "1"), 0),
        (("a", "0.9"), 0),
        (("a", "0.3"), -1),
        (("a", "0.3"), 1),
        (("b", "0.300000000004"), 3.27538),
        (("b", "0.300000000012"), 3.27538),
    ]
    if scale is Scale.LOG:
        rows = [(levels, math.exp(y * 2**-32)) for levels, y in rows]
    for ordered in (rows, rows[::-1]):
        fit = _fit(ordered, numeric=("B",), scale=scale)
        effect = next(e for e in fit.effects if e.factor == "A")
        assert not effect.resolved
        if scale is Scale.RAW:
            assert effect.standard_error == pytest.approx(1.0292042145426192, rel=1e-13)
            assert effect.low == pytest.approx(-7.14995358e-6, abs=1e-13)
        else:
            assert effect.low <= 1 < effect.high


def test_an_exact_third_touches_the_equivalence_bound():
    rows = [
        ((str(i), str(j)), value)
        for i, group in enumerate(((0, 0, 0), (3, 0, 0)))
        for j, value in enumerate(group)
        for _ in range(2)
    ]
    fit = _fit(rows, bounds={"A": ("1", "0", -2, 1)})
    result = fit.equivalence[0].result
    assert (result.estimate, result.high, result.p_value, result.verdict) == (
        1,
        1,
        0.5,
        "not_shown_equivalent",
    )


def test_two_adjacent_ratios_can_have_the_same_binary64_logarithm():
    fit = _fit(
        [(("a",), 1), (("b",), 1_000_000)] * 2,
        model="main_effects",
        scale=Scale.LOG,
        bounds={"A": ("b", "a", 0.5, 1_000_000.0000000001)},
    )
    result = fit.equivalence[0].result
    assert (result.estimate, result.high, result.p_value, result.verdict) == (
        1_000_000,
        1_000_000,
        0,
        "equivalent",
    )


def test_level_ranking_uses_the_same_weights_as_the_resolved_change():
    rows = [
        ((str(i), str(j)), value + (noise if i and j == 0 else 0))
        for i, group in enumerate(((2.0**150, 0, -(2.0**150)), (0, 0, 6)))
        for j, value in enumerate(group)
        for noise in (-1, 1)
    ]
    fit = _fit(rows, objective=ResponseObjective.MAXIMIZE)
    assert fit.best_levels["A"] == "1"
    effect = next(e for e in fit.effects if e.factor == "A")
    assert effect.estimate == 2 and effect.resolved


def test_a_ratio_exactly_on_its_bound_above_the_elimination_limit():
    rows = [
        ((f"{a:02}", b), 5.0 if a == 1 else 1.0) for a, b in product(range(37), ("-1", "0.2", "1"))
    ]
    fit = _fit(
        rows,
        model="main_effects",
        numeric=("B",),
        scale=Scale.LOG,
        bounds={"A": ("01", "00", 0.2, 5.0)},
    )
    result = fit.equivalence[0].result
    assert (result.estimate, result.high, result.p_value, result.verdict) == (
        5,
        5,
        0.5,
        "not_shown_equivalent",
    )
