"""Marginal means and contrasts whose large readings cancel, against exact arithmetic.

Every expected value is planted or comes from a rational fit in another coding.
"""

import math
import random
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import combinations, permutations, product

import numpy as np
import pytest
from scipy import stats

from app.core.response_objective import ResponseObjective
from app.core.study_levels import FactorStratum
from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget
from app.services.effects.fit import recorded
from app.services.effects.fit.contrasts import ComparisonPlan, EquivalenceContrast
from app.services.effects.fit.design import EffectsDesign, StudyUnit
from app.services.effects.fit.model import fit_effects_design
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign
from tests.high_precision_ols import fit_high_precision_ols
from tests.test_study_effects import WIDE_LIMIT

pytestmark = pytest.mark.reference

MAXIMIZE, MINIMIZE = ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE
LARGE = 2.0**54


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


def _effects(fit, factor):
    return {(e.level, e.reference): e for e in fit.effects if e.factor == factor}


def _margins(fit, factor):
    return {m.level: (m.low, m.estimate, m.high) for m in fit.margins if m.factor == factor}


def _canceling_rows(last, order):
    """B changes the mean by a third of ``last``, after readings of ±2⁵⁴ cancel."""
    rows, plots = [], []
    for a, i in enumerate(order):
        for plot, deviation in enumerate((1 / 64, -1 / 64)):
            rows += [((str(a), "0"), deviation), ((str(a), "1"), (LARGE, -LARGE, last)[i])]
            plots += [f"{a}{plot}"] * 2
    return rows, plots


@pytest.mark.parametrize("budget", [None, 0])
@pytest.mark.parametrize("last", [-3.0, 0.0])
@pytest.mark.parametrize("order", list(permutations(range(3))))
@pytest.mark.parametrize("split", [True, False])
def test_an_effect_survives_canceling_readings_in_any_level_order(
    monkeypatch, split, order, last, budget
):
    """Rounded weights of one third used to leave 0 or 1 here, depending on the first level."""
    if budget is not None:
        monkeypatch.setattr(recorded, "_GRAM_BITS", budget)
    rows, plots = _canceling_rows(last, order)
    fit = _fit(rows, plots if split else None, bounds={"B": ("1", "0", -0.5, 0.5)})
    (effect,) = _effects(fit, "B").values()
    assert effect.estimate == pytest.approx(last / 3, abs=1e-12)
    # Each B=0 cell has residuals ±1/64. A split plot gives half of that variation to each stratum.
    df = 3 if split else 6
    error = math.sqrt(6 / 64**2 / (2 if split else 1) / df / 3)
    assert effect.standard_error == pytest.approx(error, rel=1e-12)
    assert effect.resolved == (last != 0)
    term = next(term for term in fit.terms if term.factors == ("B",))
    assert term.sum_of_squares == pytest.approx(last**2 / 3, abs=1e-12)
    assert term.resolved == effect.resolved

    margins = _margins(fit, "B")
    assert margins["0"][1] == pytest.approx(0, abs=1e-12)
    assert margins["1"][1] == pytest.approx(last / 3, abs=1e-12)
    result = fit.equivalence[0].result
    assert result is not None
    assert result.estimate == pytest.approx(last / 3, abs=1e-12)
    assert result.verdict == ("not_shown_equivalent" if last else "equivalent")


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_levels_one_reading_step_apart_have_one_order(sign, order):
    """Neighboring means round to the same number, but no two of the three are equal."""
    rows = [
        ((str(a), str(b)), sign * reading)
        for a, steps in enumerate(order)
        for b, reading in enumerate((1.0, 2.0, math.nextafter(3.0, 4.0, steps=steps)))
        for _ in range(2)
    ]
    step = math.ulp(3.0) / 3
    best = str(order.index(2))
    plan = {"objective": MAXIMIZE if sign > 0 else MINIMIZE}

    calls = _fit(rows, **plan)
    assert calls.residual_sum_of_squares == 0
    assert calls.best_levels["A"] == best
    for (level, _), effect in _effects(calls, "A").items():
        assert effect.best_call == ("best" if level == best else "not_best")
        gap = 1 if level == best else order[int(level)] - 2
        assert effect.estimate == pytest.approx(sign * gap * step, rel=1e-12)

    for effects in (
        _effects(_fit(rows, response_limit=WIDE_LIMIT, **plan), "A"),
        _effects(_fit(rows, controls={"A": "1"}, **plan), "A"),
    ):
        for (level, reference), effect in effects.items():
            gap = order[int(level)] - order[int(reference)]
            assert effect.resolved
            assert effect.estimate == pytest.approx(sign * gap * step, rel=1e-12)


def test_rounding_in_a_fit_without_error_does_not_separate_levels():
    """Thirds are not stored exactly, so this additive surface leaves a residual near 10⁻¹⁷."""
    rows = [
        ((str(a), str(b)), Fraction(b + 1, 3) + (Fraction(1, 7) if a == 2 else 0))
        for a, b in product(range(3), range(4))
        if (a, b) not in {(0, 0), (1, 3)}
        for _ in range(2)
    ]
    fit = _fit(rows, model="main_effects", objective=MINIMIZE)
    assert fit.residual_sum_of_squares == 0
    assert fit.best_levels["A"] == "0"
    calls = {level: effect.best_call for (level, _), effect in _effects(fit, "A").items()}
    assert calls == {"0": "could_be_best", "1": "could_be_best", "2": "not_best"}
    assert _effects(fit, "A")["1", "0"].estimate == 0


@pytest.mark.parametrize("noise", ["0", "0.2"])
@pytest.mark.parametrize("levels", ["0137", "0259", "1348"])
def test_rounded_codes_do_not_separate_levels(levels, noise):
    """No level of A meets every setting of B, whose codes include sevenths and ninths."""
    skipped = {("a", levels[3]), ("b", levels[0]), ("c", levels[1])}
    shift = {"a": Decimal("0.7"), "b": Decimal("0.7"), "c": Decimal("-0.4")}
    rows = [
        ((a, x), Decimal("4.1") - Decimal("1.7") * int(x) + shift[a] + sign * Decimal(noise))
        for a, x in product("abc", levels)
        if (a, x) not in skipped
        for sign in (1, -1)
    ]
    plan = {"model": "main_effects", "numeric": ("B",)}
    fit = _fit(rows, objective=MAXIMIZE, response_limit=WIDE_LIMIT, **plan)
    assert fit.best_levels["A"] == "a"
    assert _effects(fit, "A")["a", "b"].estimate == 0

    # One reading step at every setting of b is a real difference.
    raised = [
        ((a, x), math.nextafter(float(y), 100) if a == "b" else float(y)) for (a, x), y in rows
    ]
    fit = _fit(raised, objective=MAXIMIZE, response_limit=WIDE_LIMIT, **plan)
    assert fit.best_levels["A"] == "b"
    assert _effects(fit, "A")["b", "a"].estimate > 0


def test_equal_stored_means_tie_when_their_decimals_differ():
    """The product 1.25⁹ · 4 equals the stored squares, but its shortest decimal is rounded."""
    power = 1.25**9
    assert Decimal(str(power)) != Decimal(power)
    pairs = {"a": (power, 4.0), "b": (2 * power, 2.0), "c": (1.0, 1.0)}
    rows = [((level,), value) for level, pair in pairs.items() for value in pair]
    fit = _fit(rows, model="main_effects", scale=Scale.LOG, objective=MAXIMIZE)
    assert fit.residual_sum_of_squares > 0
    assert fit.best_levels == {"A": "a"}


def _crossed_plots(value):
    cells = list(product((0, 1), (1, -1), (1, -1)))
    return (
        [((str(a), str((1 - b) // 2)), value(a, plot, b)) for a, plot, b in cells],
        [f"{a}{plot}" for a, plot, _ in cells],
    )


def test_noise_within_plots_leaves_whole_plot_means_exact():
    """Every plot mean is 1 or 2, although its readings differ by 2⁴⁵."""
    noise = 2.0**44
    fit = _fit(*_crossed_plots(lambda a, plot, b: 1 + a + plot * b * noise))
    assert fit.whole_plot_error.sum_of_squares == 0
    assert _margins(fit, "A") == {"0": (1, 1, 1), "1": (2, 2, 2)}
    (effect,) = _effects(fit, "A").values()
    assert (effect.low, effect.estimate, effect.high) == (1, 1, 1)
    assert effect.standard_error == 0

    # A level of B averages four readings, half of whose variation is within plots.
    width = stats.t.isf(0.025, 2) * math.sqrt(8 * noise**2 / 2 / 8)
    for low, estimate, high in _margins(fit, "B").values():
        assert estimate == 1.5
        assert (low, high) == pytest.approx((1.5 - width, 1.5 + width), rel=1e-12)
    for cell in fit.cells:
        assert cell.estimate == 1 + int(cell.levels[0])


def test_noise_between_plots_leaves_within_plot_contrasts_exact():
    noise = 2.0**44
    fit = _fit(*_crossed_plots(lambda a, plot, b: 1 + b / 2 + plot * noise))
    assert fit.residual_sum_of_squares == 0
    (effect,) = _effects(fit, "B").values()
    assert abs(effect.estimate) == 1
    assert effect.low == effect.estimate == effect.high
    width = stats.t.isf(0.025, 2) * noise * math.sqrt(8 / 2 / 8)
    for factor, means in (("A", {"0": 1, "1": 1}), ("B", {"0": 1.5, "1": 0.5})):
        for level, (low, estimate, high) in _margins(fit, factor).items():
            assert estimate == means[level]
            scale = math.sqrt(2) if factor == "A" else 1
            assert high - low == pytest.approx(2 * width * scale, rel=1e-12)


CODED = ("-1", "0.2", "1")


@pytest.mark.parametrize("step", [1, -1])
@pytest.mark.parametrize("noisy", ["within", "between"])
def test_error_in_one_stratum_does_not_enter_a_contrast_in_the_other(noisy, step):
    """The codes 0.2 · 0.2 round, so their products are not constant within plots."""
    small, large = 2.0**-20, 2.0**45
    rows, plots = [], []
    for a, plot, b in product(range(3), range(2), range(3)):
        quiet = (-1) ** plot * small
        if noisy == "within":
            # Both plots at 0.2 rise by 2⁴⁵ in each step, and every pair of plots averages 0.
            reading = (quiet, (b - 1) * large, 0.0)[a]
        else:
            # No line fits plot means of 0, 2⁴⁵ and 0, and every level of B averages the same.
            reading = (quiet * (1, 0, -1)[b], large, 0.0)[a]
        rows.append(((CODED[a], CODED[b]), reading))
        plots.append(f"{a}{plot}")
    fit = _fit(rows[::step], plots[::step], numeric=("A", "B"))

    factor = "A" if noisy == "within" else "B"
    for effect in _effects(fit, factor).values():
        assert effect.estimate == 0
        assert 0 < effect.standard_error < 2 * small
        assert not effect.resolved
    term = next(term for term in fit.terms if term.factors == (factor,))
    assert (term.sum_of_squares, term.resolved) == (0, False)
    if noisy == "within":
        for low, estimate, high in _margins(fit, "A").values():
            assert estimate == 0
            assert low < 0 < high


def test_a_subplot_level_at_the_average_code_has_no_error_within_plots():
    """At the middle of three equally spaced settings the slope does not enter the mean."""
    rows, plots = [], []
    for a, plot, x in product((0, 1), (1, -1), (0, 1, 2)):
        rows.append(((str(a), str(x)), 1 + a + plot * (x - 1) * 2.0**44))
        plots.append(f"{a}{plot}")
    fit = _fit(rows, plots, model="main_effects", numeric=("B",))
    margins = _margins(fit, "B")
    assert margins["1"] == (1.5, 1.5, 1.5)
    assert margins["0"][0] < -(2**40) < 2**40 < margins["0"][2]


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
        assert (result.estimate, result.verdict) == (0.25, "equivalent")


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


def _sum_to_zero(level, size):
    return [-1] * (size - 1) if level == size - 1 else [int(level == j) for j in range(size - 1)]


def _oracle_row(levels, sizes, interaction):
    """Code each level to sum to zero. An averaged factor then has a row of zeros."""
    parts = [
        [0] * (size - 1) if level is None else _sum_to_zero(level, size)
        for level, size in zip(levels, sizes, strict=True)
    ]
    products = [a * b for a, b in product(*parts)] if interaction else []
    return [1, *parts[0], *parts[1], *products]


@pytest.mark.parametrize("seed", range(24))
def test_random_canceling_studies_match_a_rational_fit(seed):
    """Compare means, contrasts, errors and rankings with a fit coded to sum to zero."""
    rng = random.Random(seed)
    split, interaction = seed % 2 == 0, seed % 3 != 0
    sizes = (rng.choice((2, 3)), 3)
    large = 2.0 ** rng.choice((20, 44, 50, 52, 54))
    noise = rng.choice((1 / 64, 1.0, large / 1024))
    rows, plots, cells = [], [], []
    for a in range(sizes[0]):
        means = [rng.choice((large, -large, 0.0, 1.0, -3.0)) for _ in range(sizes[1])]
        for plot in range(3):
            for b, mean in enumerate(means):
                cells.append((a, b))
                rows.append(((str(a), str(b)), mean + noise * rng.choice((-1, 0, 1))))
                plots.append(f"{a}{plot}")
    fit = _fit(
        rows,
        plots if split else None,
        model="two_factor_interactions" if interaction else "main_effects",
        objective=MAXIMIZE,
        response_limit=WIDE_LIMIT,
    )
    exact = fit_high_precision_ols(
        [_oracle_row(cell, sizes, interaction) for cell in cells], [y for _, y in rows]
    )
    variances = [exact.rss / exact.df] * 2
    if split:
        totals = [sum(exact.residuals[j : j + 3], Fraction()) for j in range(0, len(rows), 3)]
        whole = sum((value**2 for value in totals), Fraction()) / 3
        whole_df = 3 * sizes[0] - sizes[0]
        variances = [whole / whole_df, (exact.rss - whole) / (exact.df - whole_df)]
        assert fit.whole_plot_error.sum_of_squares == pytest.approx(float(whole), rel=1e-9)

    for i, factor in enumerate("AB"):
        lines = [
            _oracle_row([level if j == i else None for j in range(2)], sizes, interaction)
            for level in range(sizes[i])
        ]
        means = [
            sum((Fraction(w) * b for w, b in zip(line, exact.beta, strict=True)), Fraction())
            for line in lines
        ]
        assert fit.best_levels[factor] == str(means.index(max(means)))
        for level, (_, estimate, _) in _margins(fit, factor).items():
            assert estimate == pytest.approx(float(means[int(level)]), rel=1e-15, abs=1e-12 * noise)
        effects = _effects(fit, factor)
        assert len(effects) == len(list(combinations(lines, 2)))
        for (level, reference), effect in effects.items():
            change = float(means[int(level)] - means[int(reference)])
            row = [a - b for a, b in zip(lines[int(level)], lines[int(reference)], strict=True)]
            error = math.sqrt(variances[i] * Fraction(exact.covariance(row, row)))
            assert effect.standard_error == pytest.approx(error, rel=1e-9)
            assert effect.estimate == pytest.approx(change, rel=1e-15, abs=1e-12 * noise)
            assert effect.resolved == (abs(change) > effect.resolution_threshold)


def test_unrounded_codes_span_the_same_model():
    design = EffectsDesign(
        [(None, (a, x)) for a, x in product("ab", ("1", "2", "4"))],
        ("A", "B"),
        ("B",),
        quadratic=True,
    )
    exact = design.unrounded
    assert exact is not None
    settings = [{0: a, 1: x} for a, x in product("ab", ("1", "2", "4"))]
    rows = np.array([design.row(setting) for setting in settings])
    integers = np.array([exact.exact_row(setting) for setting in settings], dtype=float)
    assert np.linalg.matrix_rank(np.column_stack([rows, integers])) == rows.shape[1]
    assert [design.fitted_levels(row) for row in rows.tolist()] == settings

    dyadic = EffectsDesign([(None, (x,)) for x in ("0", "1", "2")], ("A",), ("A",))
    assert dyadic.unrounded is None


FAMILIES = {
    "pointwise": {},
    "tukey": {"objective": MAXIMIZE, "response_limit": WIDE_LIMIT},
    "dunnett": {"controls": {"A": "a"}},
    "hsu": {"objective": MAXIMIZE},
}


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("readings", [(1, 10), (1, 10, 2)])
def test_a_ratio_of_equal_replicates_is_rounded_once(readings, family):
    """The exponential of the binary64 logarithm of 10 is 10.000000000000002."""
    means = dict(zip("abc", readings, strict=False))
    rows = [((level,), value) for level, value in means.items() for _ in range(2)]
    fit = _fit(rows, model="main_effects", scale=Scale.LOG, **FAMILIES[family])
    for effect in fit.effects:
        assert effect.reference is not None
        ratio = means[effect.level] / means[effect.reference]
        assert effect.estimate == ratio
        assert {effect.low, effect.high} <= {ratio, 1}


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


@pytest.mark.parametrize("count, gap", [(4, 0.5), (18, 1 / 9), (20, 0.1)])
def test_incomplete_crossing_preserves_the_best_level_across_the_solve_limit(count, gap):
    rows = []
    for i in range(count):
        offset = 1e14 if i % 2 else -1e14
        points = ("-1", "0", "1", "0.2") if i and not i % 2 else ("-1", "0", "1")
        # With two settings per category the model interpolates every cell mean.
        if count == 18:
            points = ("-1", "0.2") if i == count - 1 else ("-1", "1")
        for point in points:
            if (i, point) != (count - 1, "0"):
                value = offset if i else offset + int(point)
                rows.extend([((f"{i:02}", point), value)] * 2)
    fit = _fit(rows, numeric=("B",), objective=MAXIMIZE)
    assert fit.best_levels["B"] == "1"
    effect = _effects(fit, "B")["-1", "1"]
    assert effect.resolved and effect.estimate == pytest.approx(-gap, rel=1e-13)


@pytest.mark.parametrize("scale, expected", [(Scale.RAW, 0.25), (Scale.LOG, 1.0000000000403464)])
def test_prediction_on_a_narrow_ridge_keeps_a_resolvable_mean(scale, expected):
    rows = []
    for x, step, noise in product((-1, 0, 1), (-1, 0, 1), (-1, 1)):
        value = (1 + x) / 8 + noise
        if scale == Scale.LOG:
            value = 2 ** (value * 2**-32)
        rows.append(((str(x), str(262143 * x + step)), value))
    fit = _fit(rows, numeric=("A", "B"), model="full_quadratic", scale=scale)
    upper = fit.predictor.predict({"A": 1.0, "B": 1.0})["estimate"]
    center = fit.predictor.predict({"A": 0.0, "B": 0.0})["estimate"]
    assert upper == pytest.approx(expected, rel=1e-13)
    assert upper > center


@pytest.mark.parametrize(
    "code, expected",
    [(0.7787297210837612, 0.6064199784991924), (-0.5362902931285212, 0.2876072785038752)],
)
def test_a_fitted_square_rounds_once_at_a_prediction(code, expected):
    # These inputs distinguish the nearest square from a general power on different platforms.
    rows = [(("-1",), 1), (("0",), 0), (("1",), 1)] * 2
    fit = _fit(rows, numeric=("A",), model="full_quadratic")
    prediction = fit.predictor.predict({"A": code})
    assert prediction["estimate"] == expected
    assert prediction["prediction"] == (expected, expected)


def test_a_rounded_square_keeps_two_equal_minima_tied():
    # At 1/2 + 2⁻²⁸ the code is exact but the last bit of its square is lost.
    means = [(-268435456, 402653185), (0, 0), (134217729, 0), (268435456, 134217727)]
    rows = [((str(x),), y + noise) for x, y in means for noise in (-1, 1)]
    fit = _fit(rows, numeric=("A",), model="full_quadratic", objective=MINIMIZE)
    assert fit.best_levels == {"A": "0"}
    assert _effects(fit, "A")["134217729", "0"].estimate == 0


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


@pytest.mark.parametrize("steep", ["M", "Z"])
@pytest.mark.parametrize(
    "slope, expected, inside",
    [
        (2**-5 - 2**-20, 0.999969482421875, True),
        (2**-5, 1, True),
        (2**-5 + 2**-20, 1.000030517578125, False),
    ],
)
def test_category_reference_preserves_the_stationary_point(steep, slope, expected, inside):
    rows = [
        ((str(a), str(b), label), m * a - a * a / 64 - b * b)
        for label, m in ((steep, 2**34), ("N", slope))
        for a, b in product((-1, 0, 1), repeat=2)
    ]
    fit = _fit(rows, numeric=("A", "B"), model="full_quadratic")
    analysis = fit.canonical_analysis
    assert analysis.classification == "maximum"
    point = next(s.stationary_point for s in analysis.surfaces if s.levels == ["N"])
    assert [c.coded for c in point] == [expected, 0]
    assert point[0].in_range is inside


@pytest.mark.parametrize("steep", ["M", "Z"])
@pytest.mark.parametrize("slope, expected", [(10**9 - 2**-21, "minimum"), (10**9, "ridge")])
def test_category_offsets_do_not_move_the_ridge_cutoff(steep, slope, expected):
    rows = [
        ((str(a), str(b), label), m * a + a * a + b * b)
        for label, m in ((steep, 2**34), ("N", slope))
        for a, b in product((-1, 0, 1), repeat=2)
    ]
    fit = _fit(rows, numeric=("A", "B"), model="full_quadratic")
    assert fit.canonical_analysis.classification == expected
