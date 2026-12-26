"""Decisions that must not depend on replication, model size or a recorded decimal.

Every expected value is planted or follows from setting means in closed form.
"""

import math
import random
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import product

import numpy as np
import pytest
from scipy import stats

from app.services.effects.fit.refined_tests import RefinedTest
from tests.test_study_effects_cancellation import _fit

pytestmark = pytest.mark.reference


def _even_df_quantile(df):
    """Invert the 0.95 Student probability from the finite series in Abramowitz and Stegun 26.7.3."""
    low, high = Decimal(0), Decimal(10)
    for _ in range(170):
        middle = (low + high) / 2
        square = df / (df + middle * middle)
        term = total = Decimal(1)
        for i in range(1, df // 2):
            term *= square * (2 * i - 1) / (2 * i)
            total += term
        central = middle / (df + middle * middle).sqrt() * total
        low, high = (middle, high) if central < Decimal("0.9") else (low, middle)
    return middle


@pytest.mark.parametrize("step", [1e-40, 1e-210, math.ulp(0.0)])
@pytest.mark.parametrize("direction", [1, -1])
def test_a_tiny_equivalence_endpoint_on_its_bound_survives_cancellation(step, direction):
    # RSS = 38 on two degrees of freedom. The exact 90% half-width is 18.
    rows = [
        (("a",), direction * step),
        (("b",), direction * 18),
        *((("c",), y) for y in (-5, 2, 3)),
    ]
    low, high = (-step, 40) if direction == 1 else (-40, step)
    fit = _fit(rows, model="main_effects", bounds={"A": ("b", "a", low, high)})
    result = fit.equivalence[0].result
    assert result is not None
    assert (result.low, result.high) == ((-step, 36) if direction == 1 else (-36, step))
    assert result.verdict == "not_shown_equivalent"


@pytest.mark.parametrize(
    "reading, endpoint", [(1.0000000000000013, 4.000000000000002), (1.0000000000000004, 4.0)]
)
def test_a_halfway_endpoint_rounds_to_the_even_neighbor_before_the_verdict(reading, endpoint):
    # The exact high end is reading − 15 + 18, halfway between two binary64 values.
    rows = [(("a",), 15), (("b",), reading), *((("c",), y) for y in (1, 8, 9))]
    for ordered in (rows, rows[::-1]):
        fit = _fit(ordered, model="main_effects", bounds={"A": ("b", "a", -40, endpoint)})
        result = fit.equivalence[0].result
        assert result is not None
        assert result.high == endpoint
        assert result.verdict == "not_shown_equivalent"


@pytest.mark.parametrize("step, size", [(1e-300, 1.0), (math.ulp(0.0), 2.0**110)])
def test_a_small_endpoint_stays_on_its_bound_above_the_elimination_limit(step, size):
    # The extra groups fit their own means. The exact half-width stays at 18 times size.
    rows = [(("a", "0", "00"), step), (("b", "0", "00"), 18 * size)]
    rows += [(("c", "0", "00"), y * size) for y in (-5, 2, 3)]
    rows += [(("a", b, "01"), 7 * size) for b in ("-1", "1")]
    rows += [(("a", "1e-9", f"{i:02}"), (i % 3) * size) for i in range(2, 40)]
    for ordered in (rows, rows[::-1]):
        fit = _fit(
            ordered,
            numeric=("B",),
            model="main_effects",
            bounds={"A": ("b", "a", -step, 40 * size)},
        )
        result = fit.equivalence[0].result
        assert result is not None
        assert (result.low, result.high) == (-step, 36 * size)
        assert result.verdict == "not_shown_equivalent"


def test_a_raw_change_at_a_bound_has_half_the_probability_at_any_resolution():
    rows = [(("a",), -(2.0**-200)), (("a",), 2.0**-200), (("b",), 0.1)]
    fit = _fit(rows, model="main_effects", bounds={"A": ("b", "a", -1, 0.1)})
    result = fit.equivalence[0].result
    assert result is not None
    assert result.p_value == 0.5
    assert result.verdict == "not_shown_equivalent"


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize(("height", "width", "replicates"), [(2, 2, 3), (2, 2, 67), (3, 13, 3)])
def test_an_equivalence_endpoint_on_its_bound_is_exact_at_any_size(
    height, width, replicates, split
):
    """Replicates of 0, 1 and −1 leave an error that is a ratio of small integers."""
    rows, plots, squares = [], [], 0
    for a, plot, b in product(range(height), range(replicates), range(width)):
        # Every deviation is the same across a plot, so the error is all between plots.
        deviation = (0, 1, -1)[plot % 3] if plot < replicates - replicates % 3 else 0
        rows.append(((f"{a:02}", f"{b:02}"), a / 4 + deviation / 8))
        plots.append(f"{a:02}-{plot}")
        squares += deviation**2
    df = height * (replicates - 1) if split else height * width * (replicates - 1)
    variance = Fraction(squares, 64) / df * 2 / (replicates * width)
    with localcontext(prec=50):
        error = (Decimal(variance.numerator) / variance.denominator).sqrt()
        exact = Decimal("0.25") + _even_df_quantile(df) * error
    endpoint = float(exact)
    for bound in (math.nextafter(endpoint, 0), endpoint, math.nextafter(endpoint, 9)):
        fit = _fit(rows, plots if split else None, bounds={"A": ("01", "00", -9, bound)})
        result = fit.equivalence[0].result
        assert result is not None
        assert result.high == endpoint
        assert (result.verdict == "equivalent") == (exact < Decimal(bound) and endpoint < bound)


LONG_CODES = ("-1", "0.20000000000000018", "1")


@pytest.mark.parametrize("split", [False, True])
def test_an_equivalence_endpoint_on_its_bound_is_exact_above_the_elimination_limit(split):
    """Each category has three plots with deviations 0, 1 and −1 at every numeric code."""
    rows, plots = [], []
    for a, plot, code in product(range(20), range(3), LONG_CODES):
        rows.append(((f"{a:02}", code), a / 4 + (0, 1, -1)[plot] / 8))
        plots.append(f"{a}-{plot}")
    # Of 180 readings in 60 plots, the plot means spend 20 degrees and the whole model 40.
    df = 60 - 20 if split else 180 - 40
    variance = Fraction(20 * 3 * 2, 64) / df * Fraction(2, 9)
    with localcontext(prec=50):
        error = (Decimal(variance.numerator) / variance.denominator).sqrt()
        exact = Decimal("0.25") + _even_df_quantile(df) * error
    endpoint = float(exact)
    for bound in (math.nextafter(endpoint, 0), endpoint, math.nextafter(endpoint, 9)):
        fit = _fit(
            rows,
            plots if split else None,
            numeric=("B",),
            bounds={"A": ("01", "00", -9, bound)},
            controls={"A": "00"},
        )
        result = fit.equivalence[0].result
        assert result.high == endpoint
        assert (result.verdict == "equivalent") == (exact < Decimal(bound) and endpoint < bound)


def _orders(rows, plots):
    """Yield the rows as given, reversed and shuffled, with their plots."""
    indices = list(range(len(rows)))
    for order in (indices, indices[::-1], random.Random(1).sample(indices, len(indices))):
        yield [rows[i] for i in order], [plots[i] for i in order]


@pytest.mark.parametrize("levels", [31, 32])
def test_a_small_change_beside_a_weak_direction_moves_its_equivalence_endpoint(levels):
    """Only the slope within A00 is uncertain. It cancels between two levels at one B setting."""
    rows = [(("00", "0"), y) for y in (-1.0, 0.0, 1.0)] + [(("00", "1e-9"), 0.0)]
    rows += [
        ((f"{a:02}", "-1" if a == 3 else "1"), 0.001 if a == 2 else 0) for a in range(1, levels)
    ]
    # The mean square is 1 on two degrees of freedom, so t(0.95) = 0.9 √(2 / 0.19).
    width = 0.9 * math.sqrt(2 / 0.19) * math.sqrt(2)
    for ordered, _ in _orders(rows, rows):
        for bound, verdict in ((4.13, "not_shown_equivalent"), (4.131, "equivalent")):
            fit = _fit(
                ordered,
                model="main_effects",
                numeric=("B",),
                bounds={"A": ("02", "01", -5, bound)},
                objective="maximize",
                has_response_limits=True,
            )
            result = fit.equivalence[0].result
            assert (result.estimate, result.low, result.high) == pytest.approx(
                (0.001, 0.001 - width, 0.001 + width), rel=1e-11
            )
            assert result.verdict == verdict
            assert fit.best_levels["A"] == "02"
            effect = next(e for e in fit.effects if (e.level, e.reference) == ("02", "01"))
            assert effect.estimate == pytest.approx(0.001, rel=1e-11)
            assert (effect.low + effect.high) / 2 == pytest.approx(0.001, rel=1e-11)


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("change", [0, 2**-4, 2**-2])
def test_a_large_interaction_does_not_hide_a_term_above_the_solve_limit(change, split):
    """Opposite slopes in half of the A levels cancel in both main effects."""
    codes = ("-1", "-0.20000000000000018", "0.20000000000000018", "1")
    rows, plots = [], []
    for a, plot, b in product(range(40), range(2), range(4)):
        noise = ((1, -1, -1, 1), (-1, 1, 1, -1))[plot][b] / 8
        reading = (-1) ** a * 2.0**46 * float(codes[b]) + noise + change * (b // 2 + (a < 20))
        rows.append(((f"{a:02}", codes[b]), reading))
        plots.append(f"{a:02}-{plot}")

    readings = [(int(a), Fraction(float(b)), Fraction(y)) for (a, b), y in rows]
    length = sum(b * b for _, b, _ in readings)
    slope = sum(b * y for _, b, y in readings) / length
    slopes = [sum(b * y for i, b, y in readings if i == a) / (length / 40) for a in range(40)]
    means = [sum(y for i, _, y in readings if i == a) / 8 for a in range(40)]
    error = sum((y - means[a] - slopes[a] * b) ** 2 for a, b, y in readings)
    df = 320 - 80 - 40 * split
    expected = {"B": (slope**2 * length, 1)}
    if not split:
        grand = sum(means) / 40
        expected["A"] = (8 * sum((mean - grand) ** 2 for mean in means), 39)

    for ordered, labels in _orders(rows, plots):
        fit = _fit(ordered, labels if split else None, numeric=("B",))
        assert fit.residual_sum_of_squares == pytest.approx(float(error), rel=1e-12)
        for factor, (total, count) in expected.items():
            term = next(t for t in fit.terms if t.factors == (factor,))
            probability = stats.f.sf(float(total * df / (error * count)), count, df)
            assert term.sum_of_squares == pytest.approx(float(total), rel=1e-12, abs=1e-24)
            assert term.p_value == pytest.approx(probability, rel=1e-9, abs=0)
            assert term.resolved is bool(probability < 0.05)


@pytest.mark.parametrize("exponent", [0, 103, 400])
def test_a_null_term_stays_null_beside_an_interaction_of_any_size(exponent):
    """The slopes of 32 levels cancel in pairs. Only the first level has any noise."""
    interaction = 2.0**exponent
    near = Fraction(1e-9)
    # B is centered within each level. The first level has it at −1, 1 and twice near zero.
    spread = 32 * 2 + 2 + 2 * near**2 - near**2

    def fits(change):
        rows = [
            ((f"{a:02}", str(b)), (-1) ** a * interaction * b if a else change * b)
            for a in range(33)
            for b in (-1, 1)
        ]
        rows += [(("00", "1e-9"), y) for y in (-1.0, 1.0)]
        for ordered, _ in _orders(rows, rows):
            yield _fit(ordered, numeric=("B",)).terms[:2]

    for terms in fits(0.0):
        assert [(t.sum_of_squares, t.p_value, t.resolved) for t in terms] == [(0, 1, False)] * 2

    # On two degrees of freedom p = 1 − √(SS / (SS + RSS)), which is 0.05 at SS / RSS = 361 / 39.
    # RSS is 2 plus a term of order 1e-18, and one step of the change moves p by several steps.
    boundary = math.sqrt(2 * 361 / 39 * float(spread) / 4)
    decisions = set()
    for change in (boundary * (1 - 2**-50), boundary * (1 + 2**-50)):
        squares = (2 * Fraction(change)) ** 2
        explained = squares / spread
        residual = 2 + squares / 2 - squares / (2 + near**2)
        with localcontext(prec=50):
            ratio = explained / (explained + residual)
            probability = float(1 - (Decimal(ratio.numerator) / ratio.denominator).sqrt())
        for _, term in fits(change):
            assert term.sum_of_squares == pytest.approx(float(explained), rel=1e-15)
            assert term.p_value == probability
            assert term.resolved is (probability < 0.05)
            decisions.add(term.resolved)
    assert decisions == {False, True}


@pytest.mark.parametrize("last", [-19.000000000000004, -19.0, -18.999999999999996])
def test_single_runs_in_their_own_blocks_change_no_comparison(last):
    """Each such block fits its own mean, so tests above the elimination limit must agree."""
    rows = [(("0", "0", "00"), y) for y in (-1, 1)] + [(("1", "0", "00"), last)]
    rows += [(("0", b, "01"), y) for b, y in (("-1", 2), ("0", -4), ("1", 2))]
    results = set()
    for blocks in (3, 31, 90):
        single = [(("0", "1e-9", f"{c:02}"), c % 3) for c in range(2, blocks)]
        for ordered, _ in _orders(rows + single, rows + single):
            fit = _fit(
                ordered, model="main_effects", numeric=("B",), bounds={"A": ("1", "0", -40, 40)}
            )
            term = next(t for t in fit.terms if t.factors == ("A",))
            effect = next(e for e in fit.effects if e.factor == "A")
            equivalence = fit.equivalence[0].result
            assert term.resolved is effect.resolved is (effect.high < 0) is (last < -19)
            results.add(
                (
                    *(term.sum_of_squares, term.f_statistic, term.p_value),
                    *(effect.low, effect.high),
                    *(equivalence.low, equivalence.high, equivalence.p_value),
                )
            )
    (result,) = results
    if last == -19:
        # RSS = 26 on two degrees of freedom, and the squared standard error is 19.5.
        assert result[2:5] == (0.05, -38, 0)


@pytest.mark.parametrize(
    "reading, detected", [(13.999999999999998, False), (14, False), (14.000000000000002, True)]
)
def test_a_term_with_two_degrees_at_the_test_level_above_the_elimination_limit(reading, detected):
    """Two replicates and a curve across B give RSS = 2 + 6 on two degrees of freedom."""
    rows = [((a, "0", "00"), y) for a, y in zip("aabc", (-1, 1, reading, 10), strict=True)]
    rows += [(("a", b, "01"), y) for b, y in (("-1", 1), ("0", -2), ("1", 1))]
    rows += [(("a", "1e-9", f"{c:02}"), c % 3) for c in range(2, 60)]
    for ordered, _ in _orders(rows, rows):
        fit = _fit(ordered, model="main_effects", numeric=("B",))
        term = next(t for t in fit.terms if t.factors == ("A",))
        assert term.resolved is detected
        if reading == 14:
            assert (term.sum_of_squares, term.f_statistic, term.p_value) == (152, 19, 0.05)


@pytest.mark.parametrize("step", ["1e-50", "1e-160", "1e-300"])
@pytest.mark.parametrize("blocks", [2, 15, 40])
def test_an_endpoint_just_above_a_midpoint_rounds_up_at_any_size(step, blocks):
    """RSS is 38, and the variance factor 2 + 4 step² / 3 is not quite the 2 of an exact width."""
    rows = [(("a", "0", "00"), 15.0), (("b", step, "00"), 1.0000000000000004)]
    rows += [(("c", b, "00"), y) for b, y in (("0", 1), ("0", 8), ("0", 9), ("1", 6))]
    rows += [(("a", "-1", f"{c:02}"), c % 3) for c in range(1, blocks)]
    bound = math.nextafter(4.0, 5)
    for ordered in (rows, rows[::-1]):
        fit = _fit(
            ordered, model="main_effects", numeric=("B",), bounds={"A": ("b", "a", -40, bound)}
        )
        result = fit.equivalence[0].result
        assert (result.low, result.high, result.verdict) == (-32, bound, "not_shown_equivalent")


@pytest.mark.parametrize("blocks", [2, 30, 40])
def test_an_endpoint_on_a_midpoint_rounds_to_even_at_any_size(blocks):
    """The slope of B across level c is zero and no code reaches a or b, so the width is 18."""
    rows = [(("a", "0", "00"), 15.0), (("b", "0", "00"), 1.0000000000000004)]
    rows += [(("c", b, "00"), y) for b, y in (("0", -5), ("-0.75", 2), ("0.5", 3), ("1", 0))]
    rows += [(("a", "-1", "01"), 0.00012345678901234567)]
    rows += [(("a", "1e-9", f"{c:02}"), c % 3) for c in range(2, blocks)]
    bound = math.nextafter(4.0, 5)
    for ordered in (rows, rows[::-1]):
        fit = _fit(
            ordered, model="main_effects", numeric=("B",), bounds={"A": ("b", "a", -40, bound)}
        )
        result = fit.equivalence[0].result
        assert (result.low, result.high, result.verdict) == (-32, 4, "equivalent")


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("levels", [4, 6, 32])
def test_only_an_exact_zero_is_reported_as_a_zero_sum_of_squares(levels, split):
    """Opposite slopes of 2⁴⁰ cancel in pairs, and a reading of 1 at each step adds its square."""
    large, plots = 2.0**40, 1 + split

    def fits(step):
        rows, labels = [], []
        for a, plot in product(range(levels), range(plots)):
            for b, y in (("-1", (-1) ** a * large), (step, 1.0), ("1", -((-1) ** a) * large)):
                rows.append(((f"{a:02}", b), y))
                labels.append(f"{a}-{plot}")
        for ordered, names in _orders(rows, labels):
            fit = _fit(ordered, names if split else None, numeric=("B",))
            yield next(t for t in fit.terms if t.factors == ("B",))

    for term in fits("0"):
        assert (term.sum_of_squares, term.f_statistic, term.p_value) == (0, 0, 1)
    square = Fraction(1e-150) ** 2
    for term in fits("1e-150"):
        assert term.sum_of_squares == float(2 * levels * plots * square / (9 + 3 * square))
        assert not term.resolved
    # The square of 1e-200 is positive but rounds to zero.
    with pytest.raises(AssertionError, match="non_finite_response"):
        next(fits("1e-200"))


@pytest.mark.parametrize("reading, tied", [(1.0, False), (1.0000000000000004, True)])
def test_past_the_exact_solve_limit_only_an_undecided_endpoint_is_withheld(reading, tied):
    """A group with 24 unrelated codes fits its own 25 readings and leaves the rest unchanged."""
    draw, size = random.Random(1), 24
    x = np.zeros((5 + size + 1, 4 + size))
    x[:, 0] = x[1, 1] = x[2:5, 2] = x[5:, 3] = 1
    x[5:, 4:] = [
        [draw.uniform(-1, 1) * 10 ** -draw.uniform(0, 300) for _ in range(size)]
        for _ in range(size + 1)
    ]
    y = np.array([15, reading, 1, 8, 9, *(draw.randrange(9) for _ in range(size + 1))])
    boundary = RefinedTest(x, y, None, 2, 38.0)
    contrast = [Fraction(int(j == 1)) for j in range(4 + size)]
    # The half-width is 18, so the high end is reading + 3.
    for bound, inside in ((4.0, False), (math.nextafter(4.0, 5), True)):
        result = boundary.equivalence(contrast, 0.05, (-40, bound), log_scale=False)
        if tied and result is None:
            continue
        assert result is not None
        assert (result[1], result[2], result[4]) == (reading - 33, 4, inside)
    others = [j for j in range(4 + size) if j != 1]
    squares = (Fraction(reading) - 15) ** 2 / 2
    tested = boundary.term(others, [1], 0.05)
    assert tested is not None
    assert tested[:2] == (float(squares), float(squares / 19))
