"""Pure error against exact projections of the represented readings."""

import math
import random
from decimal import Decimal
from fractions import Fraction
from itertools import product

import pytest
from scipy import stats

from app.services.effects.fit import model
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.matrix import Refusal
from app.services.effects.fit.model import fit_study_effects
from app.services.effects.fit.result import Scale, StudyEffects

pytestmark = pytest.mark.reference

CORNERS = tuple(product((0, 1), repeat=2))
NOISE = (1, -2, 0, 3, -1, 2, 2, -3)


def _read(rows, *, scale=Scale.RAW, numeric=True):
    """Fit main effects to rows of block, levels and one or more readings."""
    names = ("A", "C")[: len(rows[0][1])]
    units = [
        StudyUnit(
            f"{i:03}",
            block,
            dict(zip(names, map(str, levels), strict=True)),
            [float(v) for v in (value if isinstance(value, tuple) else (value,))],
            True,
        )
        for i, (block, levels, value) in enumerate(rows)
    ]
    result = fit_study_effects(
        units,
        names,
        scale,
        test_level=0.05,
        power=0.80,
        model="main_effects",
        declared_numeric=names if numeric else (),
    )
    assert isinstance(result, StudyEffects), result
    return result, result.fit_checks


def _left(columns, y):
    """Return the exact squared distance from y to the columns, and their rank."""
    basis = []

    def reduce(v):
        for b, size in basis:
            share = sum(p * q for p, q in zip(v, b, strict=True)) / size
            v = [p - share * q for p, q in zip(v, b, strict=True)]
        return v

    for column in columns:
        left = reduce([Fraction(v) for v in column])
        if any(left):
            basis.append((left, sum(v * v for v in left)))
    return sum(v * v for v in reduce(y)), len(basis)


def _exact(rows):
    """Return pure error, its degrees of freedom and the lack-of-fit p-value."""
    blocks, settings, values = zip(*rows, strict=True)
    y = [Fraction(float(v)) for v in values]
    by_block = [[v == label for v in blocks] for label in set(blocks)]
    by_setting = [[v == label for v in settings] for label in set(settings)]
    pure, rank = _left(by_block + by_setting, y)
    factors = [[Fraction(v) for v in column] for column in zip(*settings, strict=True)]
    rss, model_rank = _left(by_block + factors, y)
    df, lack = len(y) - rank, rank - model_rank
    f = (rss - pure) / lack / (pure / df) if pure and lack else None
    return pure, df, None if f is None else stats.f.sf(float(f), lack, df)


def _blocked(first, second):
    return [
        (block, corner, value)
        for block, values in (("1", first), ("2", second))
        for corner, value in zip(CORNERS, values, strict=True)
    ]


def _pairs(*values):
    return [
        (None, corner, value)
        for corner, pair in zip(CORNERS, values, strict=True)
        for value in pair
    ]


def _close(value, rel=1e-12):
    return pytest.approx(float(value), rel=rel, abs=0)


def _weak_direction(gap, unit, noise):
    """Put a signal of size one where A and C differ only by ``gap``, in two blocks."""
    c = ("0", 1 + Decimal(gap), 2 + 2 * Decimal(gap), "3")
    step = Decimal(unit)
    return [
        (
            str(block),
            (str(i), str(c[i])),
            5 + (0, 1, 2, 0)[i] + (40 * (i == 0) + noise[4 * block + i]) * step,
        )
        for block in (0, 1)
        for i in range(4)
    ]


@pytest.mark.parametrize("gap", ["1e-6", "1e-9", "1e-10", "1e-11"])
@pytest.mark.parametrize("unit", ["1e-6", "1e-9", "1e-10", "1e-11", "1e-12"])
def test_a_weak_model_direction_does_not_change_pure_error(gap, unit):
    noisy, identical = (_weak_direction(gap, unit, noise) for noise in (NOISE, (0,) * 8))

    pure, df, _ = _exact(noisy)
    check = _read(noisy)[1].pure_error
    assert (check.sum_of_squares, check.df, check.reason) == (_close(pure), df, None)
    assert _read(identical)[1].pure_error.sum_of_squares == 0


@pytest.mark.parametrize("gap", ["1e-9", "1e-10", "1e-11"])
@pytest.mark.parametrize("unit", ["1e-8", "1e-10", "1e-11", "1e-12"])
def test_lack_of_fit_is_detected_along_a_weak_model_direction(gap, unit):
    rows = _weak_direction(gap, unit, NOISE)
    pure, _, probability = _exact(rows)
    result, checks = _read(rows)

    assert result.residual_sum_of_squares > pure
    assert checks.lack_of_fit.p_value == _close(probability, rel=1e-3)
    assert result.warnings == ["lack_of_fit_resolved"]


def test_a_large_setting_does_not_erase_variation_at_other_settings():
    rows = _blocked((0, 100, 200, 2**52), (10, 111, 210, 2**52 + 10))
    result, checks = _read(rows)

    assert _exact(rows)[:2] == (Fraction(3, 8), 3)
    assert (checks.pure_error.sum_of_squares, checks.pure_error.df) == (_close(3 / 8), 3)
    assert result.warnings == ["lack_of_fit_resolved"]


def test_a_large_setting_does_not_erase_the_residual():
    rows = [
        (str(b), (f"L{a}", c), (0, 100, 2**52)[a] + 7 * c + 10 * b + ((b, a, c) == (1, 1, 0)))
        for b, a, c in product((0, 1), range(3), (0, 1))
    ]
    result, checks = _read(rows, numeric=False)

    assert result.residual_sum_of_squares == _close(7 / 12)
    assert checks.pure_error.sum_of_squares == _close(5 / 12)
    assert checks.lack_of_fit.p_value == _close(stats.f.sf(1, 2, 5), rel=1e-11)


@pytest.mark.parametrize("exponent", [0, 20, 40, 48, 51, 52])
def test_a_large_block_difference_does_not_change_the_fit_checks(exponent):
    shift = 2**exponent
    result, checks = _read(_blocked((0, 7, 4, 11), (shift, shift + 8, shift + 4, shift + 11)))

    assert result.residual_sum_of_squares == _close(1 / 2)
    assert checks.pure_error.sum_of_squares == _close(3 / 8)
    assert checks.lack_of_fit.sum_of_squares == _close(1 / 8, rel=1e-11)
    assert checks.lack_of_fit.f_statistic == _close(1, rel=1e-11)


@pytest.mark.parametrize("seed", range(12))
def test_random_layouts_match_exact_projections(seed):
    source = random.Random(seed)
    rows = [
        (str(block), corner, value)
        for block in range(4)
        for corner in CORNERS
        # Blocks 0–1 and 2–3 share no setting in half of the layouts.
        if seed % 2 or (block < 2) == (corner[0] == corner[1])
        for value in [
            2 ** source.choice((0, 20, 40)) * block + 1000 * corner[1] + source.randint(-3, 3)
        ]
        * source.randint(1, 2)
    ]
    pure, df, _ = _exact(rows)
    check = _read(rows)[1].pure_error

    assert check.df == df
    assert check.sum_of_squares == _close(pure)


@pytest.mark.parametrize("numeric", [True, False])
def test_models_of_equal_rank_report_one_residual(numeric):
    result, checks = _read(
        [(None, (a,), value) for a, value in ((0, 2**95), (0, 2**95), (1, 0), (1, 1))],
        numeric=numeric,
    )

    assert result.residual_sum_of_squares == checks.pure_error.sum_of_squares == _close(1 / 2)
    assert (checks.lack_of_fit.sum_of_squares, checks.lack_of_fit.df) == (0, 0)
    assert checks.lack_of_fit.reason == "no_lack_of_fit_df"


@pytest.mark.parametrize("unit", ["1e-9", "1e-12"])
def test_models_of_equal_rank_agree_along_a_weak_direction(unit):
    points = ("0", "0"), ("1", 1 + Decimal("1e-10")), ("2", "2")
    rows = [
        (None, points[i // 2], 5 + (i // 2 == 1) + noise * Decimal(unit))
        for i, noise in enumerate(NOISE[:6])
    ]
    result, checks = _read(rows)

    pure = _close(_exact(rows)[0], rel=1e-11)
    assert result.residual_sum_of_squares == pure
    assert checks.pure_error.sum_of_squares == pure
    assert checks.lack_of_fit.df == 0


@pytest.mark.parametrize("step", [Fraction(1, 2**90), Fraction(1, 2**52)])
def test_a_small_replicate_difference_survives_a_large_lack_of_fit(step):
    base = step == Fraction(1, 2**52)
    result, checks = _read(_pairs((base, base + step), (2, 2), (4, 4), (1, 1)))

    assert checks.pure_error.sum_of_squares == _close(step**2 / 2)
    assert checks.lack_of_fit.f_statistic == _close(
        checks.lack_of_fit.sum_of_squares / (step**2 / 8)
    )
    assert result.warnings == ["lack_of_fit_resolved"]


def test_an_error_mean_square_below_the_smallest_number_still_tests_lack_of_fit():
    rows = _pairs((0, 4e-162), (0, 0), (0, 0), (4e-160, 4e-160))
    result, checks = _read(rows)

    assert checks.pure_error.sum_of_squares == float(_exact(rows)[0]) > 0
    assert result.residual_sum_of_squares > checks.pure_error.sum_of_squares
    assert checks.lack_of_fit.f_statistic is not None
    assert result.warnings == ["lack_of_fit_resolved"]


def test_an_f_statistic_beyond_the_reporting_range_keeps_its_p_value():
    rows = _pairs((0, 2.0**-513), (0,), (0,), (1,))
    result, checks = _read(rows)

    assert checks.pure_error.sum_of_squares == 2.0**-1027
    # F on one and one degrees of freedom is a squared Cauchy variable.
    tail = 2 / math.pi * math.sqrt(2.0**-1027 / checks.lack_of_fit.sum_of_squares)
    assert checks.lack_of_fit.f_statistic is None
    assert checks.lack_of_fit.p_value == _close(tail)
    assert result.warnings == ["lack_of_fit_resolved"]


def test_a_pure_error_that_underflows_withholds_the_fit():
    rows = _pairs((0, 2.0**-540), (2, 2), (4, 4), (1, 1))
    units = [
        StudyUnit(str(i), None, {"A": str(a), "C": str(c)}, [float(value)], True)
        for i, (_, (a, c), value) in enumerate(rows)
    ]
    result = fit_study_effects(
        units, ("A", "C"), Scale.RAW, test_level=0.05, power=0.8, model="main_effects"
    )

    assert isinstance(result, Refusal)
    assert result.reason == "non_finite_response"


@pytest.mark.parametrize("rss", [0.0, 0.25])
def test_a_residual_below_pure_error_is_not_tested(monkeypatch, rss):
    check = model.study_fit_checks

    def understated(fit, *args, **kwargs):
        monkeypatch.setattr(fit, "residual_total", rss)
        return check(fit, *args, **kwargs)

    monkeypatch.setattr(model, "study_fit_checks", understated)
    rows = _blocked((0, 7, 4, 11), (3, 11, 7, 14))
    rows += [("1", ("0.5", "0.5"), 6), ("2", ("0.5", "0.5"), 9)]
    result, checks = _read(rows)

    assert (checks.pure_error.sum_of_squares, checks.pure_error.reason) == (_close(2 / 5), None)
    for check, df in (checks.lack_of_fit, 2), (checks.curvature, 1):
        assert check.model_dump() == {
            "sum_of_squares": None,
            "df": df,
            "f_statistic": None,
            "p_value": None,
            "reason": None,
        }
    assert result.warnings == []


@pytest.mark.parametrize("offset", [0, 5000, 10000, 1000000])
@pytest.mark.parametrize("interaction", [0, 2, 5])
def test_recorded_decimals_decide_whether_pure_error_is_zero(offset, interaction):
    corners = [offset + Decimal(v) / 10 for v in (0, 7, 4, 11 + interaction)]
    result, checks = _read(_blocked(corners, [v + Decimal("0.3") for v in corners]))

    assert result.residual_sum_of_squares == _close(interaction**2 / 200, rel=1e-6)
    assert (checks.pure_error.sum_of_squares, checks.pure_error.df) == (0, 3)
    assert checks.pure_error.reason == checks.lack_of_fit.reason == "zero_pure_error"
    assert result.warnings == []


def test_recorded_decimals_survive_an_origin_with_finer_steps():
    first = [Decimal("879609302220.8") + Decimal(v) / 10 for v in (0, 7, 4, 16)]
    second = [v + Decimal("2638827906662.4") for v in first]
    _, checks = _read(_blocked(first, second))

    assert (checks.pure_error.df, checks.pure_error.reason) == (3, "zero_pure_error")


def test_recorded_decimals_one_step_apart_leave_pure_error():
    rows = _blocked((0.3, 7, 4, 20), (0.1 + 0.2, 7, 4, 20))
    pure, df, _ = _exact(rows)
    check = _read(rows)[1].pure_error

    assert (check.sum_of_squares, check.df, check.reason) == (_close(pure), df, None)


def test_a_fractional_step_between_unit_means_leaves_pure_error():
    low, high = 2.0**40, math.nextafter(2.0**40, math.inf)
    even = [(low + 100 * i, low + 100 * i) for i in (1, 2, 4)]
    result, checks = _read(_pairs(((low, low), (low, high)), *((v, v) for v in even)))

    assert checks.pure_error.sum_of_squares == _close(((high - low) / 2) ** 2 / 2)
    assert result.warnings == ["lack_of_fit_resolved"]


@pytest.mark.parametrize("scale", list(Scale))
def test_rounding_a_unit_mean_does_not_create_pure_error(scale):
    levels = (3, 7), (2, 11), (5, 13), (1, 6)

    def unit(block, a, c):
        day, first, second, joint = (
            pair[i] for pair, i in zip(levels, (block, a, c, a * c), strict=True)
        )
        if scale is Scale.LOG:
            return day * first * second * joint
        # Three runs per unit leave thirds that binary64 rounds.
        return day + first + second + joint, day + first + second + joint, day + 1 + first

    _, checks = _read(
        _blocked(*([unit(block, *corner) for corner in CORNERS] for block in (0, 1))), scale=scale
    )

    assert (checks.pure_error.df, checks.pure_error.reason) == (3, "zero_pure_error")
