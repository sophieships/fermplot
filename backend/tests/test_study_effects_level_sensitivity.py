"""Fits whose decisions or residual depend on rounding the entered numeric levels."""

import math
import random
import sys
from dataclasses import replace
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import product

import numpy as np
import pytest

from app.services.effects.fit import (
    ComparisonPlan,
    Scale,
    StudyEffects,
    StudyEffectsDesign,
    StudyUnit,
    critical_values,
    fit_effects_design,
    fit_payload,
)
from app.services.effects.fit import level_sensitivity as module
from app.services.effects.fit.critical_values import ComparisonCriticals
from app.services.effects.fit.level_replay import ExactRows
from app.services.effects.fit.level_screen import critical_shift, reported_comparisons
from app.services.effects.fit.level_sensitivity import (
    EnteredFit,
    LevelSensitivity,
    level_sensitivity,
)

pytestmark = pytest.mark.reference

STEP = 2.0**-47
# Readings are 1000(B - A), so D has no effect.
CLOSE = [
    (("0.2", "0.200", "-1"), 0),
    (("0.2", "0.202", "1"), 2),
    (("0.9", "0.900", "-1"), 0),
    (("0.9", "0.901", "1"), 1),
] * 2


def _fit(
    names,
    rows,
    *,
    numeric=None,
    blocks=None,
    model="main_effects",
    interaction=(),
    scale=Scale.RAW,
    **plan,
):
    numeric = tuple(names if numeric is None else numeric)
    units = [
        StudyUnit(
            f"{i:03d}",
            blocks[i] if blocks else None,
            dict(zip(names, map(str, levels), strict=True)),
            value if isinstance(value, list) else [value],
            True,
        )
        for i, (levels, value) in enumerate(rows)
    ]
    selection = StudyEffectsDesign(
        units, tuple(names), model, numeric_factors=numeric, interaction_factors=interaction
    )
    result = fit_effects_design(
        selection,
        [unit.responses for unit in selection.units],
        scale,
        test_level=0.05,
        power=0.8,
        max_cells=None,
        declared_numeric=numeric,
        comparisons=ComparisonPlan(**plan),
    )
    assert isinstance(result, StudyEffects)
    return selection, result


def _check(selection, result, *, terms=None, effects=None):
    left_out = {unit.unit_id for unit in result.left_out}
    cells = [
        cell
        for unit, cell in zip(selection.units, selection.cells, strict=True)
        if unit.unit_id not in left_out
    ]
    return level_sensitivity(
        EnteredFit(selection.design, cells, result.predictor.fit),
        result.terms if terms is None else terms,
        result.effects if effects is None else effects,
    )


def _report(result):
    names = {unit.unit_id: unit.unit_id for unit in result.units}
    return fit_payload(
        result, {key: [] for key in names}, names, dict.fromkeys("ABD"), {}
    ).model_dump(mode="json")


def _detected(result, *factors):
    return next(term for term in result.terms if term.factors == factors).resolved


def _effect(result, factor):
    return next(effect for effect in result.effects if effect.factor == factor)


def _one_stored_matrix(shift, reading=33 + STEP):
    """Move one level by a few units of 10⁻¹⁷, which its binary64 code cannot show."""
    with localcontext(prec=40):
        levels = [str(Decimal(n).scaleb(-17)) for n in (0, 255 * 2**47 - shift, 766 * 2**47, 2**57)]
    readings = (32.0, reading, 34.0, 32.0)
    rows = [
        ((a, b, int(a == 1)), y) for a, b, y in zip((0, 1, 3, 4), levels, readings, strict=True)
    ]
    return [*rows, rows[0]]


@pytest.mark.parametrize("plan", [{}, {"objective": "maximize"}])
@pytest.mark.parametrize(
    "shift, named", [(-2, ()), (-1, ()), (0, ()), (1, (("D",),)), (2, (("D",),))]
)
def test_the_same_stored_fit_is_judged_on_its_entered_levels(shift, named, plan):
    # D is worth 1 - shift response steps at the entered levels.
    selection, result = _fit("ABD", _one_stored_matrix(shift), **plan)
    unshifted, _ = _fit("ABD", _one_stored_matrix(0))
    assert np.array_equal(selection.matrix, unshifted.matrix)
    assert result.residual_sum_of_squares == 0
    assert _detected(result, "D")
    reported = _report(result)
    assert reported["level_sensitivity_checked"] is True
    terms = reported["terms"]
    assert tuple(tuple(t["factors"]) for t in terms if t.get("level_sensitive")) == named
    assert all(t.get("level_sensitive", True) for t in terms)


def test_a_step_hidden_by_rounding_is_named():
    selection, result = _fit("ABD", _one_stored_matrix(-1, reading=33.0))
    assert not _detected(result, "D")
    assert _check(selection, result).terms == (("D",),)


def test_a_tie_depends_on_rounding_a_level_below_one_half():
    # Clearing denominators gives both −2⁶³ and 2⁶³ in the same column.
    with localcontext(prec=70):
        middle = Decimal("0.5") - Decimal(2) ** -63
    rows = [((0, "a"), 0), ((2, "a"), 2), ((middle, "b"), 0.5), ((0, "a"), 0)]
    selection, result = _fit("AD", rows, numeric="A")
    assert not _detected(result, "D")
    assert not _effect(result, "D").resolved
    assert _check(selection, result).terms == (("D",),)


@pytest.mark.parametrize("steps", [-2, -1, 1, 2])
def test_a_genuine_step_is_not_named(steps):
    selection, result = _fit("ABD", _one_stored_matrix(0, reading=33 + steps * STEP))
    assert _effect(result, "D").estimate == steps * STEP
    assert _check(selection, result).terms == ()


@pytest.mark.parametrize(
    "rows",
    [
        # Each reading of b is one step from the line through a.
        [((0, "a"), 8), ((3, "a"), 11), ((2, "b"), 10 + 2**-49), ((0, "c"), 16)],
        [((0, "a"), 8), ((3, "a"), 11), ((1, "b"), 9 - 2**-49), ((0, "c"), 16.3125)],
        # The line passes through zero at 2, far below the rounding of its coded level.
        [((0, "a"), -2), ((5, "a"), 3), ((2, "b"), 2**-112), ((2, "c"), 2**-112 + 2**-120)],
    ],
)
def test_a_small_step_beside_a_rounded_level_is_not_named(rows):
    selection, result = _fit("AD", [*rows, rows[0]], numeric="A")
    assert all(effect.resolved for effect in result.effects if effect.factor == "D")
    assert _check(selection, result).terms == ()


def test_a_comparison_reversed_by_rounding_is_named():
    # The readings of a equal A, so b is 10⁻¹⁷ above them.
    rows = [((0, "a"), 0), ((3, "a"), 3), (("0.99999999999999999", "b"), 1), ((0, "a"), 0)]
    selection, result = _fit("AD", rows, numeric="A", objective="minimize")
    effect = _effect(result, "D")
    assert (effect.level, effect.reference) == ("b", "a")
    assert effect.estimate < 0 and effect.resolved
    assert not _detected(result, "D")
    assert _check(selection, result).terms == (("D",),)


def test_a_log_ratio_that_prints_as_one_keeps_its_direction():
    rows = [((0, "a"), 1), ((3, "a"), 1), ((1, "b"), [1, 1, 1 + 2**-52]), ((0, "a"), 1)]
    selection, result = _fit("AD", rows, numeric="A", scale=Scale.LOG)
    effect = _effect(result, "D")
    assert effect.estimate == 1 and effect.resolved
    assert _check(selection, result).terms == ()


def test_an_unreportable_entered_block_mean_preserves_the_stored_fit():
    # The stored mean of the four codes is 0.25. On the entered levels it lies just
    # above the code of block b, pushing that block's log mean past the reporting limit.
    rows = [
        ((-1,), math.exp(-200)),
        ((1,), math.exp(200)),
        (("0.24999999999999999",), sys.float_info.max),
        (("0.75",), math.exp(150)),
    ]
    selection, result = _fit("A", [*rows, rows[0]], blocks="aabca", scale=Scale.LOG)
    assert next(m.estimate for m in result.margins if m.level == "b") == sys.float_info.max
    assert _check(selection, result).terms == ()


def test_single_steps_agree_with_a_closed_form():
    # Three units at level a fix the line, so b differs from it by one exact number.
    rng = random.Random(43)
    named = 0
    for _ in range(300):
        low, high = sorted(rng.sample(range(10), 2))
        near = rng.randint(1, 9)
        middle = near + Decimal(rng.randint(-3, 3)).scaleb(-17)
        reading = near + rng.randint(-2, 2) * math.ulp(float(near))
        rows = [((low, "a"), low), ((high, "a"), high), ((middle, "b"), reading), ((low, "a"), low)]
        selection, result = _fit("AD", rows, numeric="A")
        assert result.residual_sum_of_squares == 0
        # A test accepts a zero on the reading as stored or, if they are close, as printed.
        change = Fraction(reading) - Fraction(middle)
        rounding = Fraction(str(reading)) - Fraction(reading)
        mean = Fraction(2 * low + high, 3)
        spread = Fraction(2 * (high - low) ** 2, 3)
        leverage = 1 + Fraction(1, 3) + (Fraction(middle) - mean) ** 2 / spread
        values = sorted({float(low), float(high), reading})
        center = math.fsum([low, high, reading, low]) / 4
        size = math.hypot(*(v - center for v in (low, high, reading, low)))
        gap = min(b - a for a, b in zip(values, values[1:], strict=False))
        shifts = [change, change + rounding] if abs(rounding) <= gap / 4 else [change]
        floor = Fraction(min(2.0**-52 * size, gap / 4))
        detected = min(map(abs, shifts)) ** 2 / leverage > floor**2
        effect = _effect(result, "D")
        sign = (change > 0) - (change < 0)
        reported = ((effect.estimate > 0) - (effect.estimate < 0)) * (
            1 if effect.level == "b" else -1
        )
        differs = sign != reported or detected != _detected(result, "D")
        named += differs
        assert (("D",) in _check(selection, result).terms) == differs
    assert named >= 10


@pytest.mark.parametrize(
    "scale, value",
    [
        (Scale.RAW, float),
        (Scale.RAW, lambda y: [y - 2**-40, y, y + 2**-40]),
        (Scale.LOG, lambda y: 2.0**y),
    ],
)
@pytest.mark.parametrize("numeric", ["ABD", "AB"])
def test_an_idle_factor_beside_close_decimals_is_named(numeric, scale, value):
    rows = [(levels, value(y)) for levels, y in CLOSE]
    selection, result = _fit("ABD", rows, numeric=numeric, scale=scale)
    assert _detected(result, "D")
    assert _check(selection, result).terms == (("D",),)


def test_a_block_has_no_factor_name():
    rows = [((a, b), float(y)) for (a, b, _), y in CLOSE]
    selection, result = _fit("AB", rows, blocks=[levels[2] for levels, _ in CLOSE])
    assert _check(selection, result).terms == ((),)


@pytest.mark.parametrize("effect", [-(2**-24), 2**-24])
def test_a_real_effect_beside_close_decimals_is_not_named(effect):
    rows = [(levels, y + effect * int(levels[2])) for levels, y in CLOSE]
    selection, result = _fit("ABD", rows)
    assert _effect(result, "D").estimate == pytest.approx(2 * effect)
    assert _check(selection, result).terms == ()


def test_recorded_decimals_are_solved_on_the_entered_levels():
    # The readings are -3.7 - 13.1A - 5.5(B - A), and D has no effect. Their change to
    # recorded decimals is a hundred million times the zero threshold.
    rows = [
        (("0.6", "0.600000003", "-1"), -11.5600000165),
        (("0.6", "0.600000001", "1"), -11.5600000055),
        (("0.8", "0.800000004", "-1"), -14.180000022),
        (("0.8", "0.800000001", "1"), -14.1800000055),
    ] * 2
    selection, result = _fit("ABD", rows)
    assert _detected(result, "D")
    assert _check(selection, result).terms == (("D",),)


def test_equal_recorded_decimals_tie_on_the_entered_levels_too():
    # The readings equal -A as decimals. As stored, b is 7 × 10⁻¹³ from the line through a.
    rows = [((a, d), -float(a)) for a, d in (("8.002", "a"), ("8", "a"), ("6", "b"))]
    selection, result = _fit("AD", [*rows, rows[0]], numeric="A")
    assert _effect(result, "D").estimate == 0
    assert _check(selection, result).terms == ()


def test_recorded_decimals_far_from_the_stored_readings_do_not_tie():
    # The decimals average 0.15 in every unit, but the canceling readings are stored as 0.1484.
    pair = [100000000000000.3, -1e14]
    rows = [((0, "a"), pair), ((3, "a"), pair), ((1, "b"), 0.15), ((0, "a"), pair)]
    selection, result = _fit("AD", rows, numeric="A")
    assert _effect(result, "D").estimate == pytest.approx(0.0015625)
    assert _check(selection, result).terms == ()


def test_a_stored_value_on_the_zero_threshold_does_not_hide_a_conflict():
    # The readings are 2(B - A). The stored D sum of squares is within a step of the floor².
    levels = ((28, 29, 0), (21, 23, 1), (15, 17, 0), (23, 24, 0), (8, 9, 0), (15, 16, 0))
    rows = [((a, b, d), 2.0 * (b - a)) for a, b, d in (*levels, (14, 14, 1))]
    selection, result = _fit("ABD", rows)
    assert _check(selection, result).terms == ((("D",),) if _detected(result, "D") else ())


def test_an_interaction_is_named_apart_from_its_factors():
    # The readings are 100(B - A)(1 + D).
    points = [("0.3", 3), ("0.3", 0), ("0.4", 4), ("0.4", 1), ("0.9", 3), ("0.9", 3)]
    rows = [
        ((a, str(Decimal(a) + Decimal(j) / 100), d), float(j * (1 + d)))
        for (a, j), d in product(points, (0, 1))
    ]
    selection, result = _fit("ABD", rows, model="two_factor_interactions")
    assert _detected(result, "A", "B")
    assert _check(selection, result).terms == (("A", "B"),)


def test_a_main_effect_is_tested_without_its_interactions():
    # The readings are 1000(B - A) + D(4E - 1)/2²⁰. The second part averages to zero over
    # the runs, so the D test is zero. It does not over the levels of E, so D's means differ.
    rows = [
        ((*levels, e), y + 2**-20 * int(levels[2]) * (4 * e - 1))
        for levels, y in CLOSE[:4]
        for e in (0, 0, 0, 1)
    ]
    selection, result = _fit("ABDE", rows, model="two_factor_interactions", interaction=("D", "E"))
    assert _detected(result, "D")
    assert _effect(result, "D").estimate == pytest.approx(2**-19)
    assert _check(selection, result).terms == (("D",),)


def test_an_entered_effect_hidden_by_a_large_interaction_is_named():
    # The D×E interaction hides D in the projection. The exact D sum of squares is zero
    # on the stored rows and 1.38 × 10⁻²⁸ on the entered rows, above the squared floor.
    rows = [
        ((*levels, e), y + levels[2] * (4 * e - 1))
        for levels, y in _one_stored_matrix(-1, reading=33.0)
        for e in (0, 0, 0, 1)
    ]
    selection, result = _fit("ABDE", rows, model="two_factor_interactions", interaction=("D", "E"))
    assert not _detected(result, "D")
    assert _effect(result, "D").estimate == 1
    assert _check(selection, result).terms == (("D",),)


def test_an_interaction_averages_over_the_entered_levels():
    # The missing cell makes the means come from the model, not from the tested cells. D's change
    # reverses if the mean of A moves from 2 to 2.0625, and A's if D's levels weigh one to three.
    rows = [((a, "a"), 10 + 3 * a) for a in (0, 1, 5)] + [((a, "b"), 18.25 - a) for a in (0, 5)]
    selection, result = _fit("AD", rows, numeric="A", model="two_factor_interactions")
    assert result.residual_sum_of_squares == 0
    changes = {(e.factor, e.level, e.reference): e.estimate for e in result.effects}
    assert changes["A", "5", "0"] == pytest.approx(5)
    assert changes["D", "b", "a"] == pytest.approx(0.25)
    assert _check(selection, result).terms == ()


def test_a_rounded_product_of_exact_codes_is_named():
    # The readings of a equal 2²⁰AE. Both codes of b are exact, but their product is not.
    with localcontext(prec=40):
        near = str(1 - Decimal(2) ** -30)
    corners = [((a, e, "a"), 2.0**20 * a * e) for a, e in product((-1, 1), repeat=2)]
    rows = [*corners, corners[0], ((near, near, "b"), 2.0**20 - 2.0**-9)]
    selection, result = _fit(
        "AED", rows, numeric="AE", model="two_factor_interactions", interaction=("A", "E")
    )
    assert _effect(result, "D").estimate == 0
    assert _check(selection, result).terms == (("D",),)


def test_a_limit_of_the_estimator_is_not_blamed_on_the_levels():
    # The balanced D contrast survives the much larger A×D interaction on either coding.
    rows = [((a, d), 2.0**44 * (a - 2) * d + d) for a, d in product((0, 1, 5), (-1, 1))] * 2
    selection, result = _fit("AD", rows, model="two_factor_interactions")
    assert _detected(result, "D")
    assert next(t for t in result.terms if t.factors == ("D",)).sum_of_squares == 12
    assert _effect(result, "D").estimate == 2
    assert _check(selection, result).terms == ()


def test_distinct_levels_that_share_a_code_are_named():
    rows = [(0, 0), (0, 1), (1, 0), ("1.000000000000000001", 1), (3, 0), (3, 1)]
    selection, result = _fit("AB", [(row, float(round(float(row[0])))) for row in rows])
    pair = next(
        e for e in result.effects if {e.level, e.reference} == {"1", "1.000000000000000001"}
    )
    assert pair.estimate == 0 and not pair.resolved
    assert _check(selection, result).terms == (("A",),)


def test_an_idle_factor_with_levels_that_share_a_code_is_not_named():
    rows = [(a, b) for a in (0, 1, "1.000000000000000001", 3) for b in (0, 1)]
    selection, result = _fit("AB", [(row, float(row[1])) for row in rows[:-1]])
    assert not _detected(result, "A")
    assert _check(selection, result).terms == ()


def test_a_missing_unit_leaves_the_other_rows_checked():
    rows = [*CLOSE, (("0.8", "0.85", "1"), None)]
    selection, result = _fit("ABD", rows)
    assert len(result.left_out) == 1
    assert _check(selection, result).terms == (("D",),)


def test_replicates_do_not_use_the_work_limit(monkeypatch):
    fitted = _fit("ABD", [*CLOSE * 32, CLOSE[0]])
    assert _check(*fitted) == LevelSensitivity((("D",),), None, True)
    monkeypatch.setattr(module, "_SETTINGS", 4)
    assert _check(*fitted) == LevelSensitivity((("D",),), None, True)
    monkeypatch.setattr(module, "_SETTINGS", 3)
    assert _check(*fitted) == LevelSensitivity((), None, False)


def test_work_beyond_the_limits_is_reported_as_unchecked(monkeypatch):
    longer = {"0.202": "0.202" + "0" * 400 + "1"}
    rows = [((a, longer.get(b, b), d), y) for (a, b, d), y in CLOSE]
    unchecked = LevelSensitivity((), None, False)
    assert _check(*_fit("ABD", rows)) == unchecked
    # The stored codes of CLOSE need more bits than its entered levels. The other design
    # needs more bits for its entered levels.
    monkeypatch.setattr(module, "_GRAM_BITS", 4**2 * 100)
    assert _check(*_fit("ABD", CLOSE)) == unchecked
    assert _check(*_fit("ABD", _one_stored_matrix(2))) == unchecked
    assert _check(*_fit("ABD", ROUNDED)) == unchecked


def test_only_false_detections_are_named_in_random_layouts():
    # The readings are (B - A) / step exactly, so A and B matter and C and D do not.
    rng = random.Random(43)
    fitted = detected = 0
    while fitted < 60:
        step = Decimal(1).scaleb(-rng.choice((2, 3, 6, 10)))
        lows = [Decimal(n) / 10 for n in sorted(rng.sample(range(1, 10), 2))]
        shift = {point: rng.randint(0, 4) for point in product(lows, (-1, 1))}
        if len({shift[a, 1] - shift[a, -1] for a in lows}) == 1:
            continue
        fitted += 1
        rows = [
            ((a, f"{a + shift[a, d] * step:f}", c, d), float(shift[a, d]))
            for a, d, c in product(lows, (-1, 1), (-1, 1))
        ]
        selection, result = _fit("ABCD", rows)
        assert result.residual_sum_of_squares == 0
        false = tuple(t.factors for t in result.terms if t.resolved and t.factors[0] in "CD")
        detected += bool(false)
        assert _check(selection, result).terms == false
    assert detected >= 10


# The readings are 100(B - A), so D has no effect. The rounded codes leave a residual.
ROUNDED = [
    (("0.3", "0.31", "1"), 1),
    (("0.3", "0.32", "1"), 2),
    (("0.2", "0.23", "0"), 3),
    (("0.9", "0.92", "1"), 2),
    (("0.4", "0.4", "0"), 0),
    (("0.5", "0.53", "0"), 3),
]


@pytest.mark.parametrize("scale, value", [(Scale.RAW, float), (Scale.LOG, lambda y: 2.0**y)])
@pytest.mark.parametrize("repeats", [1, 50])
def test_a_detection_beside_a_rounding_residual_is_named(scale, value, repeats):
    rows = [(levels, value(y)) for levels, y in ROUNDED * repeats]
    selection, result = _fit("ABD", rows, scale=scale)
    assert 0 < result.residual_sum_of_squares < 1e-26
    assert _detected(result, "D")
    assert _check(selection, result) == LevelSensitivity((("D",),), True, True)


@pytest.mark.parametrize("effect", [2.0**-40, -(2.0**-24)])
def test_a_real_effect_beside_a_rounding_residual_is_not_named(effect):
    rows = [(levels, y + effect * int(levels[2])) for levels, y in ROUNDED]
    selection, result = _fit("ABD", rows)
    assert result.residual_sum_of_squares > 0
    assert _detected(result, "D")
    assert _check(selection, result) == LevelSensitivity((), True, True)
    assert _report(result)["residual_level_sensitive"] is True


@pytest.mark.parametrize("rows, residual", [(CLOSE, None), (ROUNDED, True)])
def test_a_report_that_differs_from_the_stored_rows_is_not_blamed_on_the_levels(rows, residual):
    rows = [(levels, y + 2.0**-20 * int(levels[2])) for levels, y in rows]
    selection, result = _fit("ABD", rows)
    terms = [replace(term, resolved=term.factors != ("D",)) for term in result.terms]
    assert all(term.resolved for term in result.terms)
    assert _check(selection, result, terms=terms) == LevelSensitivity((), residual, False)
    effects = [replace(e, resolved=False) if e.factor == "D" else e for e in result.effects]
    assert _check(selection, result, effects=effects) == LevelSensitivity((), residual, False)


def test_a_small_real_residual_is_not_blamed_on_the_levels():
    rows = [(levels, y + 2.0**-40 * (i == 3)) for i, (levels, y) in enumerate(ROUNDED)]
    selection, result = _fit("ABD", rows)
    assert 0 < result.residual_sum_of_squares < 1e-22
    assert _check(selection, result) == LevelSensitivity((), False, True)


@pytest.mark.parametrize("exact", [False, True])
def test_replicate_variation_below_the_threshold_stays_a_residual(exact, monkeypatch):
    # The readings add one offset per block to each setting, except for one step in the first.
    settings = [(0, 0), (1, 0), (3, 1)] * 2
    readings = [1 + 2.0**-52, 8, 0, 6, 13, 5]
    rows = list(zip(settings, readings, strict=True))
    selection, result = _fit("AD", rows, numeric="A", blocks="xxxyyy")
    assert 0 < result.residual_sum_of_squares < 1e-31
    if exact:
        monkeypatch.setattr(module.LevelScreen, "keeps_tests", lambda *_: False)
    else:
        monkeypatch.setattr(module, "_SETTINGS", 0)
    assert _check(selection, result) == LevelSensitivity((), False, True)


def test_measured_scatter_is_settled_without_an_exact_solution(monkeypatch):
    monkeypatch.setattr(module, "_SETTINGS", 0)
    for rows in (CLOSE, ROUNDED, CLOSE * 40):
        noisy = [(levels, y + 0.01 * (i % 3)) for i, (levels, y) in enumerate(rows)]
        assert _check(*_fit("ABD", noisy)) == LevelSensitivity((), False, True)


def test_the_proven_bound_agrees_with_the_exact_check(monkeypatch):
    rng = random.Random(7)
    plans = [{}, {"objective": "maximize"}, {"objective": "minimize"}, {"controls": {"D": "b"}}]
    fitted = []
    for plan in plans * 3:
        points = [(rng.randint(1, 9), rng.randint(0, 4), d) for d in "abc" for _ in range(4)]
        rows = [
            ((f"0.{a}", f"{a / 10 + j / 100:.2f}", d), j + (d == "b") + rng.gauss(0, 0.1))
            for a, j, d in points
        ]
        fitted.append(_fit("ABD", rows, numeric="AB", **plan))
    settled = [_check(*fit) for fit in fitted]
    assert settled == [LevelSensitivity((), False, True)] * len(fitted)
    monkeypatch.setattr(module.LevelScreen, "keeps_tests", lambda *_: False)
    assert [_check(*fit) for fit in fitted] == settled


@pytest.mark.parametrize(
    "rows, resolved",
    [
        (
            [
                (("0.2", "0.20", "-1"), 0.015046708398767327),
                (("0.8", "0.83", "-1"), 2.968739353638106),
                (("0.2", "0.23", "-1"), 2.995430419206204),
                (("0.9", "0.94", "-1"), 3.957239593266853),
                (("0.5", "0.54", "1"), 4.09639955816701),
                (("0.4", "0.41", "-1"), 1.0495447117242698),
                (("0.9", "0.94", "1"), 4.024841809327596),
                (("0.7", "0.71", "1"), 1.0262806636057666),
            ],
            False,
        ),
        (
            [
                (("0.5", "0.51", "-1"), 1.0007160412408123),
                (("0.9", "0.90", "-1"), -0.044807273410147896),
                (("0.8", "0.82", "1"), 1.9616971990669232),
                (("0.7", "0.72", "-1"), 2.036151063385883),
                (("0.3", "0.32", "1"), 1.9223387064965634),
                (("0.7", "0.74", "-1"), 4.047004919057135),
                (("0.9", "0.91", "-1"), 1.0182045805218027),
                (("0.6", "0.61", "1"), 0.9588442300730394),
            ],
            True,
        ),
    ],
)
def test_a_test_moved_across_its_cutoff_is_named(rows, resolved, monkeypatch):
    # The p-value of D is within 10⁻¹⁵ of 0.05, with a residual SD near one.
    selection, result = _fit("ABD", rows)
    assert _detected(result, "D") == resolved
    assert _check(selection, result) == LevelSensitivity((("D",),), False, True)
    monkeypatch.setattr(module, "_SETTINGS", 7)
    assert _check(selection, result) == LevelSensitivity((), False, False)
    report = _report(_fit("ABD", rows)[1])
    assert report["level_sensitivity_checked"] is False
    assert report["residual_level_sensitive"] is False

    moved = [(levels, y + 1e-9 * int(levels[2])) for levels, y in rows]
    assert _check(*_fit("ABD", moved)).terms == ()


@pytest.mark.parametrize(
    "plan, adjustment, rows",
    [
        (
            {},
            "tukey_kramer",
            [
                (("0.9", "0.93", "a"), 3),
                (("0.3", "0.30", "b"), -(2.0**-49)),
                (("0.5", "0.50", "a"), 0),
                (("0.5", "0.52", "b"), 2 - 2.0**-49),
                (("0.8", "0.83", "c"), 7),
                (("0.6", "0.62", "c"), 6),
                (("0.8", "0.83", "a"), 3),
            ],
        ),
        (
            {"controls": {"D": "a"}},
            "dunnett",
            [
                (("0.3", "0.31", "b"), 1 - 2.0**-49),
                (("0.4", "0.41", "a"), 1),
                (("0.3", "0.32", "c"), 6),
                (("0.9", "0.93", "b"), 3 - 2.0**-49),
                (("0.1", "0.11", "b"), 1 - 2.0**-49),
                (("0.6", "0.60", "c"), 4),
                (("0.9", "0.91", "b"), 1 - 2.0**-49),
            ],
        ),
        (
            {"objective": "minimize"},
            "hsu",
            [
                (("0.9", "0.91", "b"), 1 - 2.0**-49),
                (("0.8", "0.81", "b"), 1 - 2.0**-49),
                (("0.6", "0.61", "a"), 1),
                (("0.8", "0.81", "b"), 1 - 2.0**-49),
                (("0.7", "0.70", "b"), -(2.0**-49)),
                (("0.9", "0.92", "b"), 2 - 2.0**-49),
                (("0.4", "0.40", "c"), 4),
            ],
        ),
    ],
)
def test_a_comparison_hidden_by_a_rounding_residual_is_named(plan, adjustment, rows):
    # Level b is a few steps below a, and c is far from both. The D test detects c either way.
    selection, result = _fit("ABD", rows, numeric="AB", **plan)
    effects = [
        e for e in result.effects if e.factor == "D" and {e.level, e.reference} == {"a", "b"}
    ]
    assert effects and not any(effect.resolved for effect in effects)
    assert {effect.adjustment for effect in effects} == {adjustment}
    assert _detected(result, "D")
    assert _check(selection, result) == LevelSensitivity((("D",),), True, True)
    assert _check(selection, result, effects=()).terms == ()


def _pairs(means, spread=1):
    return [((level,), mean + sign * spread) for level, mean in means for sign in (-1, 1)]


@pytest.mark.parametrize(
    "single, others, reading, level, z, named",
    [
        ("a", "bc", 0.5, "0.50000000000000005", 2e-17, ()),
        ("a", "bc", 0.5, "0.49999999999999998", 8e-18, (("D",),)),
        # The leading level comes last in the design and first in the report.
        ("c", "ab", 0.5 - 2.0**-54, "0.50000000000000005", 4.22e-17, ()),
    ],
)
def test_each_level_is_compared_at_its_own_critical_value(single, others, reading, level, z, named):
    # On the entered levels the single unit leads or trails by 2.44 standard errors. The
    # critical value is 2.31 for its level and 2.49 for the others, so only a deficit rules
    # a level out.
    readings = [(-1, -1), (1, 1), (0, -z), (0, z)]
    rows = [((level, single), reading)] + [((x, d), y) for d in others for x, y in readings]
    selection, result = _fit("AD", rows, numeric="A", objective="minimize")
    assert _effect(result, "D").level == single
    assert _check(selection, result) == LevelSensitivity(named, False, True)


# The entered levels turn a contrast with the control, which moves the critical value from
# 3.0754063 to 3.0754214, or add one that the stored codes lose, which moves it from
# 3.0650 to 3.1957. The t statistic of the first level lies between the two values.
MOVED = [
    ("0.7", [("-1", 3.368947), ("0.7", 0), ("0.70000000000003", 0), ("1", 0.105)]),
    ("3", [("0", 3.4), ("1", 1.5), ("2.99999999999999999", 0), ("3", 0)]),
]


@pytest.mark.parametrize("control, means", MOVED)
def test_a_critical_value_moved_across_a_comparison_is_named(control, means, monkeypatch):
    plan = {"model": "full_quadratic", "controls": {"A": control}}
    selection, result = _fit("A", _pairs(means), **plan)
    first = next(effect for effect in result.effects if effect.level == means[0][0])
    assert first.resolved
    assert _check(selection, result) == LevelSensitivity((("A",),), False, True)

    # Bonferroni's limit settles a change this large without a new critical value.
    larger = _fit("A", _pairs([(means[0][0], means[0][1] * 1.3), *means[1:]]), **plan)
    monkeypatch.setattr(critical_values, "_RESPONSE_COMPARISON_BUDGET", 0)
    assert _check(selection, result) == LevelSensitivity((), False, False)
    assert _check(*larger) == LevelSensitivity((), False, True)


def test_a_comparison_at_the_moved_critical_value_is_unchecked():
    # The entered critical value is 3.07542135, so t is within a part in 10⁸ of it.
    control, means = MOVED[0]
    rows = _pairs([(means[0][0], 3.07542135 * math.sqrt(1.2)), *means[1:]])
    selection, result = _fit("A", rows, model="full_quadratic", controls={"A": control})
    assert _check(selection, result) == LevelSensitivity((), False, False)


def test_random_draws_do_not_settle_a_comparison(monkeypatch):
    # Six contrasts share two nearly confounded slopes, so their critical value has no quadrature.
    rng = random.Random(5)
    points = [(rng.randint(1, 9), rng.randint(0, 4), d) for d in "abcdefg" for _ in range(2)]
    noise = [rng.gauss(0, 1) for _ in points]

    def fit(shift):
        rows = [
            ((f"0.{a}", f"{a / 10 + j * 1e-12:.13f}", d), e + shift * (d == "c"))
            for (a, j, d), e in zip(points, noise, strict=True)
        ]
        fitted = _fit("ABD", rows, numeric="AB", controls={"D": "a"})
        return fitted, next(effect for effect in fitted[1].effects if effect.level == "c")

    _, effect = fit(0)
    fitted, effect = fit(effect.critical * effect.standard_error - effect.analysis_estimate)
    assert effect.analysis_estimate == pytest.approx(effect.critical * effect.standard_error)
    for name in ("simulated_critical", "integrated_critical"):
        monkeypatch.setattr(critical_values, name, None)
    assert _check(*fitted) == LevelSensitivity((), False, False)


@pytest.mark.parametrize("objective, best", [("maximize", 1), ("minimize", -1)])
@pytest.mark.parametrize(
    "mean, calls, named", [(0, [0, 0, 0], ()), (30, [-1, 0, 0], (("A",),)), (-30, [1, -1, -1], ())]
)
def test_levels_that_share_a_code_tie_beside_a_residual(objective, best, mean, calls, named):
    # The stored codes hide which of the last two levels is better. The slope decides it.
    means = [("0", 0), ("2.99999999999999999", best * mean), ("3", best * mean)]
    selection, result = _fit("A", _pairs(means), objective=objective)
    fit, design = result.predictor.fit, selection.design
    comparisons = reported_comparisons(design, result.effects)[0]
    assert ExactRows(design, fit.boundary, 0.05).directions(comparisons, (), best) == calls
    assert _check(selection, result) == LevelSensitivity(named, False, True)


@pytest.mark.parametrize("scale", [1, 2.0**-533])
def test_a_subnormal_sum_of_squares_does_not_settle_a_test(scale):
    # The slope has p = 0.05 on the entered levels and one binary64 step less as stored.
    readings = (-1, 0.09543251456921545, 1, 1)
    rows = [((a,), y * scale) for a, y in zip(("-1", "0.7", "1", "1"), readings, strict=True)]
    selection, result = _fit("A", rows)
    assert _detected(result, "A")
    assert _check(selection, result) == LevelSensitivity((("A",),), False, True)


@pytest.mark.parametrize("one_sided", [False, True])
@pytest.mark.parametrize("df", [1, 5, 30])
@pytest.mark.parametrize("angles", [(0.5, 2), (1e-5, 2), (3.14, 2)])
def test_the_bound_covers_a_critical_value_whose_contrasts_turn(angles, df, one_sided):
    def critical(turn):
        plane = np.array([0, angles[0] + turn, angles[1]])
        criticals = ComparisonCriticals(df, 0.05)
        family = criticals.admit(np.cos(plane[:, None] - plane), one_sided=one_sided)
        assert family is not None
        return criticals.critical(family)

    stored = critical(0)
    for turn in (1e-4, -1e-3, 1e-2):
        bound = critical_shift(abs(turn) / math.pi, stored, 3, df, 0.05, one_sided=one_sided)
        assert abs(critical(turn) - stored) <= bound < math.inf


def test_a_reversal_beside_a_small_real_residual_is_named():
    rows = [
        (("0.8", "0.83", "a"), 3),
        (("0.7", "0.72", "b"), 2 + 2.0**-50),
        (("0.4", "0.43", "b"), 3 - 2.0**-50),
        (("0.2", "0.22", "b"), 2 + 2.0**-50),
        (("0.6", "0.60", "b"), -(2.0**-50)),
        (("0.4", "0.40", "b"), -(2.0**-50)),
    ]
    selection, result = _fit("ABD", rows, numeric="AB")
    assert _detected(result, "D")
    assert _effect(result, "D").estimate < 0
    assert _check(selection, result) == LevelSensitivity((("D",),), False, True)


def test_levels_without_rounding_need_no_check(monkeypatch):
    monkeypatch.setattr(module, "_SETTINGS", 0)
    rows = [((a, d), float(a + d)) for a, d in product((-1, 0, 1), (0, 1))]
    assert _check(*_fit("AD", rows)) == LevelSensitivity((), None, True)
    noisy = [(levels, y + 0.1 * (i == 2)) for i, (levels, y) in enumerate(rows)]
    assert _check(*_fit("AD", noisy)) == LevelSensitivity((), False, True)
    assert _check(*_fit("AD", noisy, numeric=())) == LevelSensitivity((), False, True)


@pytest.mark.parametrize("rows", [CLOSE, ROUNDED])
def test_a_split_plot_fit_is_reported_as_unchecked(rows):
    selection, result = _fit("ABD", rows)
    terms = [replace(term, error_stratum="sub_plot") for term in result.terms]
    assert _check(selection, result, terms=terms) == LevelSensitivity((), None, False)


def test_only_false_detections_are_named_beside_rounding_residuals():
    # The readings are (B - A) / step exactly, so every residual comes from rounding.
    rng = random.Random(5)
    fitted = detected = 0
    while fitted < 40:
        step = Decimal(1).scaleb(-rng.choice((2, 3, 4)))
        points = [
            (Decimal(rng.randint(1, 9)) / 10, rng.randint(0, 4), *rng.choices((-1, 1), k=2))
            for _ in range(12)
        ]
        rows = [((a, f"{a + j * step:f}", c, d), float(j)) for a, j, c, d in points]
        selection, result = _fit("ABCD", rows)
        if not result.residual_sum_of_squares:
            continue
        fitted += 1
        false = tuple(t.factors for t in result.terms if t.resolved and t.factors[0] in "CD")
        detected += bool(false)
        assert _check(selection, result) == LevelSensitivity(false, True, True)
    assert detected >= 3


@pytest.mark.parametrize("level", ["0.999999999999999999", "0.99999999999999994"])
def test_two_entered_levels_retain_their_numerical_tie_when_their_codes_coincide(level):
    rows = [
        ((0, 0), 0),
        ((0, 0.5), 0.5000000000000001),
        ((level, 1), 1),
        ((1, 2), 2),
    ]
    selection, result = _fit("AB", rows)
    assert not _detected(result, "A")
    assert _check(selection, result) == LevelSensitivity((), None, True)
