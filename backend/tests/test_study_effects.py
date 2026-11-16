"""The study effects model on hand-built studies; every expected number is derived here."""

import math
import random
from statistics import fmean

import pytest
from scipy import optimize, stats

from app.services.study_effects import (
    LeftOutReason,
    LeftOutUnit,
    Refusal,
    RefusalReason,
    Scale,
    StudyEffects,
    StudyUnit,
    fit_study_effects,
)

EXACT = 1e-9
R = RefusalReason


def _unit(unit_id, levels, *responses, block="1", declared=True):
    return StudyUnit(unit_id, block, levels, responses, declared)


def _fit(units, factors=("A", "B"), scale=Scale.RAW, kind=StudyEffects):
    result = fit_study_effects(units, factors, scale)
    assert isinstance(result, kind), result
    return result


def _refusal(units, factors=("A", "B"), scale=Scale.RAW):
    return _fit(units, factors, scale, kind=Refusal)


def _t(df):
    return stats.t.isf(0.025, df)


def _resolvable(df):
    critical = _t(df)

    def shortfall(delta):
        power = stats.nct.sf(critical, df, delta) + stats.nct.cdf(-critical, df, delta)
        return power - 0.8

    return optimize.brentq(shortfall, 0.0, 100.0, xtol=1e-14)


def _effect(result, factor, level):
    return next(e for e in result.effects if (e.factor, e.level) == (factor, level))


def _margin(result, factor, level):
    return next(m for m in result.margins if (m.factor, m.level) == (factor, level))


def _cell(result, *levels):
    return next(c for c in result.cells if c.levels == levels)


def _term(result, *factors):
    return next(t for t in result.terms if t.factors == factors)


def _assert_interval(found, estimate, half_width, back=float):
    assert found.estimate == pytest.approx(back(estimate), rel=1e-9, abs=EXACT)
    assert found.low == pytest.approx(back(estimate - half_width), rel=1e-9, abs=EXACT)
    assert found.high == pytest.approx(back(estimate + half_width), rel=1e-9, abs=EXACT)


# (A, B) -> one unit in each of blocks 1, 2 and 3.
BLOCKED = {
    ("a1", "b1"): (10.0, 11.0, 9.5),
    ("a1", "b2"): (14.0, 16.0, 12.5),
    ("a2", "b1"): (13.0, 13.0, 13.5),
    ("a2", "b2"): (19.0, 22.0, 19.5),
}


def test_balanced_blocked_factorial_matches_the_textbook_two_way_analysis():
    units = [
        _unit(f"{a}{b}-{k}", {"A": a, "B": b}, value, block=str(k))
        for (a, b), values in BLOCKED.items()
        for k, value in enumerate(values, start=1)
    ]
    result = _fit(units)

    y = {(a, b, k): v for (a, b), vs in BLOCKED.items() for k, v in enumerate(vs, start=1)}
    grand = fmean(y.values())
    cell = {key: fmean(values) for key, values in BLOCKED.items()}
    mean_a = {a: fmean(v for (i, _, _), v in y.items() if i == a) for a in ("a1", "a2")}
    mean_b = {b: fmean(v for (_, j, _), v in y.items() if j == b) for b in ("b1", "b2")}
    mean_k = {k: fmean(v for (_, _, m), v in y.items() if m == k) for k in (1, 2, 3)}
    ss_block = 4 * sum((m - grand) ** 2 for m in mean_k.values())
    ss_a = 6 * sum((m - grand) ** 2 for m in mean_a.values())
    ss_b = 6 * sum((m - grand) ** 2 for m in mean_b.values())
    ss_ab = 3 * sum((cell[a, b] - mean_a[a] - mean_b[b] + grand) ** 2 for a, b in cell)
    ss_error = sum((v - grand) ** 2 for v in y.values()) - ss_block - ss_a - ss_b - ss_ab
    df = 3 * 2
    mse = ss_error / df
    t = _t(df)

    assert result.residual_df == df
    assert result.residual_sum_of_squares == pytest.approx(ss_error, rel=1e-9)
    assert result.residual_sd == pytest.approx(math.sqrt(mse), rel=1e-9)
    assert [term.factors for term in result.terms] == [(), ("A",), ("B",), ("A", "B")]
    for factors, ss, numerator in (
        ((), ss_block, 2),
        (("A",), ss_a, 1),
        (("B",), ss_b, 1),
        (("A", "B"), ss_ab, 1),
    ):
        term = _term(result, *factors)
        f_statistic = ss / numerator / mse
        assert term.sum_of_squares == pytest.approx(ss, rel=1e-9)
        assert (term.numerator_df, term.denominator_df) == (numerator, df)
        assert term.f_statistic == pytest.approx(f_statistic, rel=1e-9)
        assert term.p_value == pytest.approx(stats.f.sf(f_statistic, numerator, df), rel=1e-7)
        assert term.resolved is bool(stats.f.sf(f_statistic, numerator, df) < 0.05)

    for key, mean in cell.items():
        found = _cell(result, *key)
        assert found.units == 3
        _assert_interval(found, mean, t * math.sqrt(mse / 3))
    for factor, means, per_level in (("A", mean_a, 6), ("B", mean_b, 6), (None, mean_k, 4)):
        levels = [str(level) if factor is None else level for level in means]
        for level, mean in zip(levels, means.values(), strict=True):
            _assert_interval(_margin(result, factor, level), mean, t * math.sqrt(mse / per_level))
        for level, mean in list(zip(levels, means.values(), strict=True))[1:]:
            difference = mean - next(iter(means.values()))
            error = math.sqrt(mse * 2 / per_level)
            effect = _effect(result, factor, level)
            assert effect.reference == levels[0]
            _assert_interval(effect, difference, t * error)
            assert effect.smallest_resolvable == pytest.approx(_resolvable(df) * error, rel=1e-7)
            assert effect.resolved is bool(abs(difference) > t * error)

    leverage = 1 / 3 + 1 / 4 - 1 / 12
    standardised = {
        f"{a}{b}-{k}": (v - cell[a, b] - mean_k[k] + grand) / math.sqrt(mse * (1 - leverage))
        for (a, b, k), v in y.items()
    }
    for unit in result.units:
        assert unit.standardised_residual == pytest.approx(standardised[unit.unit_id], rel=1e-9)
    largest = max(standardised, key=lambda key: abs(standardised[key]))
    assert result.largest_residual.unit_id == largest
    assert result.left_out == ()


UNEQUAL = {
    ("a1", "b1"): (5.0, 6.0, 7.0, 6.5),
    ("a1", "b2"): (8.0, 9.5),
    ("a2", "b1"): (7.0, 8.5),
    ("a2", "b2"): (12.0, 11.0, 13.5),
}


def test_unbalanced_terms_are_each_tested_against_the_model_without_them():
    units = [
        _unit(f"{a}{b}-{i}", {"A": a, "B": b}, v)
        for (a, b), values in UNEQUAL.items()
        for i, v in enumerate(values)
    ]
    result = _fit(units)

    n = {key: len(values) for key, values in UNEQUAL.items()}
    mean = {key: fmean(values) for key, values in UNEQUAL.items()}
    within_cells = sum((v - mean[key]) ** 2 for key, values in UNEQUAL.items() for v in values)

    def adjusted(cell):
        """Sum of squares of a two-level factor after the other: (Σ w d)² / Σ w per level."""
        weights = [n[cell(1, j)] * n[cell(2, j)] / (n[cell(1, j)] + n[cell(2, j)]) for j in (1, 2)]
        differences = [mean[cell(2, j)] - mean[cell(1, j)] for j in (1, 2)]
        weighted = sum(w * d for w, d in zip(weights, differences, strict=True))
        return weighted**2 / sum(weights)

    ss_a = adjusted(lambda i, j: (f"a{i}", f"b{j}"))
    ss_b = adjusted(lambda i, j: (f"a{j}", f"b{i}"))
    by_b = [UNEQUAL["a1", b] + UNEQUAL["a2", b] for b in ("b1", "b2")]
    within_b = sum((v - fmean(values)) ** 2 for values in by_b for v in values)
    ss_ab = within_b - ss_a - within_cells
    df = 11 - 4
    mse = within_cells / df

    assert result.residual_sum_of_squares == pytest.approx(within_cells, rel=1e-9)
    for factors, ss in ((("A",), ss_a), (("B",), ss_b), (("A", "B"), ss_ab)):
        assert _term(result, *factors).sum_of_squares == pytest.approx(ss, rel=1e-9)
        assert _term(result, *factors).f_statistic == pytest.approx(ss / mse, rel=1e-9)

    difference = fmean(mean["a2", b] - mean["a1", b] for b in ("b1", "b2"))
    error = math.sqrt(mse * sum(1 / count for count in n.values()) / 4)
    _assert_interval(_effect(result, "A", "a2"), difference, _t(df) * error)
    for key, cell_mean in mean.items():
        _assert_interval(_cell(result, *key), cell_mean, _t(df) * math.sqrt(mse / n[key]))


ONE_WAY = {"5": (3.1, 2.9), "10": (4.0, 4.4, 4.6), "20": (6.0, 5.5, 6.3, 5.8)}


def _one_way_units():
    return [
        _unit(f"{level}-{index}", {"A": level}, value)
        for level, values in ONE_WAY.items()
        for index, value in enumerate(values)
    ]


def _extra(*responses, level="20", block="1", declared=True):
    return _unit("x", {"A": level}, *responses, block=block, declared=declared)


@pytest.mark.parametrize(
    ("scale", "forward", "back"),
    [(Scale.RAW, float, float), (Scale.LOG, math.log, math.exp)],
)
def test_unbalanced_one_way_reports_group_means_and_ratios_on_the_log_scale(scale, forward, back):
    result = _fit(_one_way_units(), factors=("A",), scale=scale)

    data = {level: [forward(v) for v in values] for level, values in ONE_WAY.items()}
    means = {level: fmean(values) for level, values in data.items()}
    counts = {level: len(values) for level, values in data.items()}
    grand = fmean(v for values in data.values() for v in values)
    ss_between = sum(counts[level] * (means[level] - grand) ** 2 for level in data)
    ss_within = sum((v - means[level]) ** 2 for level, values in data.items() for v in values)
    df = 9 - 3
    mse = ss_within / df
    t = _t(df)

    assert result.scale is scale
    assert [term.factors for term in result.terms] == [("A",)]
    assert {e.factor for e in result.effects} | {m.factor for m in result.margins} == {"A"}
    term = result.terms[0]
    assert term.sum_of_squares == pytest.approx(ss_between, rel=1e-9)
    assert term.f_statistic == pytest.approx(ss_between / 2 / mse, rel=1e-9)
    assert [margin.level for margin in result.margins] == ["5", "10", "20"]
    for level, mean in means.items():
        _assert_interval(
            _margin(result, "A", level), mean, t * math.sqrt(mse / counts[level]), back
        )
        assert _cell(result, level).units == counts[level]
    for level in ("10", "20"):
        difference = means[level] - means["5"]
        error = math.sqrt(mse * (1 / counts[level] + 1 / counts["5"]))
        effect = _effect(result, "A", level)
        assert effect.reference == "5"
        _assert_interval(effect, difference, t * error, back)
        assert effect.smallest_resolvable == pytest.approx(back(_resolvable(df) * error), rel=1e-7)
        assert effect.resolved is bool(abs(difference) > t * error)
    for unit in result.units:
        level, index = unit.unit_id.split("-")
        residual = data[level][int(index)] - means[level]
        expected = residual / math.sqrt(mse * (1 - 1 / counts[level]))
        assert unit.response == pytest.approx(data[level][int(index)], rel=1e-12)
        assert unit.standardised_residual == pytest.approx(expected, rel=1e-9)


MU, BLOCK_TWO = 10.0, -1.5
ALPHA = {"a1": 0.0, "a2": 3.0}
BETA = {"b1": 0.0, "b2": 1.0, "b3": -2.0}
ALPHA_BETA = {("a2", "b3"): 4.0}


def _planted(a, b, block):
    block_effect = BLOCK_TWO if block == "2" else 0.0
    return MU + block_effect + ALPHA[a] + BETA[b] + ALPHA_BETA.get((a, b), 0.0)


def _planted_units(counts):
    return [
        _unit(f"{a}{b}-{block}-{index}", {"A": a, "B": b}, _planted(a, b, block), block=block)
        for (a, b), per_block in counts.items()
        for block, count in zip(("1", "2"), per_block, strict=True)
        for index in range(count)
    ]


BALANCED = {(a, b): (1, 1) for a in ALPHA for b in BETA}
UNBALANCED = {
    ("a1", "b1"): (3, 1),
    ("a1", "b2"): (1, 2),
    ("a1", "b3"): (0, 1),
    ("a2", "b1"): (2, 2),
    ("a2", "b2"): (1, 0),
    ("a2", "b3"): (1, 3),
}


@pytest.mark.parametrize("counts", [BALANCED, UNBALANCED], ids=["balanced", "unbalanced"])
def test_noiseless_design_recovers_every_planted_effect(counts):
    result = _fit(_planted_units(counts))

    assert result.residual_sd == pytest.approx(0.0, abs=EXACT)
    planted = {
        (None, "2"): BLOCK_TWO,
        ("A", "a2"): ALPHA["a2"] + fmean(ALPHA_BETA.get(("a2", b), 0.0) for b in BETA),
        ("B", "b2"): BETA["b2"],
        ("B", "b3"): BETA["b3"] + fmean(ALPHA_BETA.get((a, "b3"), 0.0) for a in ALPHA),
    }
    assert {(e.factor, e.level) for e in result.effects} == set(planted)
    for key, value in planted.items():
        _assert_interval(_effect(result, *key), value, 0.0)
    for a in ALPHA:
        for b in BETA:
            mean = fmean(_planted(a, b, block) for block in ("1", "2"))
            _assert_interval(_cell(result, a, b), mean, 0.0)


GAMMA, ALPHA_GAMMA, BETA_GAMMA, ALPHA_BETA_22 = 3.0, -2.0, 0.5, 1.5


def _three_way(a, b, c):
    a, b, c = a == "2", b == "2", c == "2"
    main = 20.0 + 2.0 * a - 1.0 * b + GAMMA * c
    return main + ALPHA_BETA_22 * (a and b) + ALPHA_GAMMA * (a and c) + BETA_GAMMA * (b and c)


def test_three_factors_have_three_two_factor_interactions():
    levels = ("1", "2")
    units = [
        _unit(f"{a}{b}{c}-{r}", {"A": a, "B": b, "C": c}, _three_way(a, b, c))
        for a in levels
        for b in levels
        for c in levels
        for r in range(2)
    ]
    result = _fit(units, factors=("A", "B", "C"))

    pairs = [("A", "B"), ("A", "C"), ("B", "C")]
    assert [t.factors for t in result.terms] == [("A",), ("B",), ("C",), *pairs]
    assert result.residual_df == 16 - 7
    assert result.residual_sd == pytest.approx(0.0, abs=EXACT)
    for factor, planted in (
        ("A", 2.0 + ALPHA_BETA_22 / 2 + ALPHA_GAMMA / 2),
        ("B", -1.0 + ALPHA_BETA_22 / 2 + BETA_GAMMA / 2),
        ("C", GAMMA + ALPHA_GAMMA / 2 + BETA_GAMMA / 2),
    ):
        assert _effect(result, factor, "2").estimate == pytest.approx(planted, abs=EXACT)
    for cell in result.cells:
        assert cell.estimate == pytest.approx(_three_way(*cell.levels), abs=EXACT)
    assert len(result.cells) == 8


def test_unblocked_units_form_their_own_block():
    units = [
        _unit(f"{block}-{a}-{r}", {"A": a}, 5.0 + (a == "y") + 2.0 * (block == "1"), block=block)
        for block in (None, "1")
        for a in ("x", "y")
        for r in range(2)
    ]
    result = _fit(units, factors=("A",))

    assert [margin.level for margin in result.margins if margin.factor is None] == [None, "1"]
    block = _effect(result, None, "1")
    assert block.reference is None
    assert block.estimate == pytest.approx(2.0, abs=EXACT)


@pytest.mark.parametrize(
    ("scale", "values", "response"),
    [(Scale.RAW, (3.5, 4.5), 4.0), (Scale.LOG, (2.0, 8.0), math.log(4.0))],
)
def test_technical_replicates_are_averaged_on_the_analysis_scale(scale, values, response):
    single = _fit([*_one_way_units(), _extra(4.0, level="10")], ("A",), scale)
    averaged = _fit([*_one_way_units(), _extra(*values, level="10")], ("A",), scale)

    replicated = next(unit for unit in averaged.units if unit.unit_id == "x")
    assert (replicated.response, replicated.technical_replicates) == (response, 2)
    for name in ("terms", "cells", "margins", "effects", "residual_sd"):
        assert getattr(averaged, name) == getattr(single, name)


def test_a_unit_without_a_response_is_left_out_and_counted():
    complete = _fit(_one_way_units() + [_unit("20-9", {"A": "20"}, 5.0)], factors=("A",))
    units = _one_way_units() + [
        _unit("10-9", {"A": "10"}, None),
        _unit("20-9", {"A": "20"}, 5.0, None),
    ]
    result = _fit(units, factors=("A",))

    assert result.left_out == (LeftOutUnit("10-9", LeftOutReason.MISSING_RESPONSE),)
    assert "10-9" not in {unit.unit_id for unit in result.units}
    partial = next(unit for unit in result.units if unit.unit_id == "20-9")
    assert (partial.response, partial.technical_replicates) == (5.0, 1)
    assert (result.terms, result.effects) == (complete.terms, complete.effects)


def test_a_unit_alone_in_a_cell_has_no_standardised_residual():
    values = {("a1", "b1"): (4.0, 5.0), ("a1", "b2"): (7.0, 9.0), ("a2", "b1"): (6.0, 6.5)}
    units = [
        _unit(f"{a}{b}-{i}", {"A": a, "B": b}, v)
        for (a, b), vs in values.items()
        for i, v in enumerate(vs)
    ] + [_unit("a2b2-0", {"A": "a2", "B": "b2"}, 12.0)]
    result = _fit(units)

    alone = next(unit for unit in result.units if unit.unit_id == "a2b2-0")
    assert alone.standardised_residual is None
    assert result.largest_residual is not None
    assert result.largest_residual.unit_id != "a2b2-0"


def test_shuffled_input_gives_the_same_result_to_the_bit():
    units = [
        _unit(
            unit.unit_id,
            unit.levels,
            unit.responses[0] + ((index * 7919) % 13 - 6) / 10,
            unit.responses[0] + ((index * 104729) % 11 - 5) / 10,
            unit.responses[0] + ((index * 31) % 17 - 8) / 7,
            block=unit.block,
        )
        for index, unit in enumerate(_planted_units(UNBALANCED))
    ] + [_unit("missing", {"A": "a1", "B": "b1"}, None)]
    expected = repr(_fit(units))

    for seed in range(5):
        rng = random.Random(seed)
        shuffled = []
        for unit in units:
            responses = list(unit.responses)
            rng.shuffle(responses)
            levels = list(unit.levels.items())
            rng.shuffle(levels)
            shuffled.append(_unit(unit.unit_id, dict(levels), *responses, block=unit.block))
        rng.shuffle(shuffled)
        assert repr(_fit(shuffled)) == expected


@pytest.mark.parametrize(
    ("extra", "scale", "refused"),
    [
        (_extra(6.1, declared=False), Scale.RAW, (R.UNDECLARED_REPLICATES, "x", (), ())),
        (_extra(6.1, math.nan), Scale.RAW, (R.NON_FINITE_RESPONSE, "x", (), ())),
        (_extra(-math.inf), Scale.RAW, (R.NON_FINITE_RESPONSE, "x", (), ())),
        (_extra(0.0), Scale.LOG, (R.NON_POSITIVE_RESPONSE, "x", (), ())),
        (_extra(6.1, -1.0), Scale.LOG, (R.NON_POSITIVE_RESPONSE, "x", (), ())),
        (_extra(None, level="40"), Scale.RAW, (R.EMPTY_CELL, None, ("A",), ("40",))),
        (_extra(None, block="2"), Scale.RAW, (R.EMPTY_CELL, None, (), ("2",))),
    ],
)
def test_a_unit_or_design_without_a_number_is_refused_by_name(extra, scale, refused):
    refusal = _refusal(_one_way_units() + [extra], factors=("A",), scale=scale)

    assert (refusal.reason, refusal.unit_id, refusal.factors, refusal.levels) == refused


def test_a_non_positive_response_is_fitted_on_the_raw_scale():
    _fit(_one_way_units() + [_extra(0.0, -1.0)], factors=("A",))


def _two_by_two(value, block=lambda a, b: "1", replicates=2):
    return [
        _unit(f"{a}{b}-{i}", {"A": a, "B": b}, value(a, b, i), block=block(a, b))
        for a in ("a1", "a2")
        for b in ("b1", "b2")
        for i in range(replicates)
    ]


CONFOUNDED = {("a1", "b1"): "1", ("a2", "b2"): "1", ("a1", "b2"): "2", ("a2", "b1"): "2"}


@pytest.mark.parametrize(
    ("units", "refused"),
    [
        (
            [_unit(f"u{i}", {"A": f"a{i % 2}", "B": "b1"}, i) for i in range(6)],
            (R.SINGLE_LEVEL_FACTOR, ("B",), ()),
        ),
        (
            _two_by_two(lambda a, b, i: None if (a, b) == ("a2", "b2") else 1.0 + i),
            (R.EMPTY_CELL, ("A", "B"), ("a2", "b2")),
        ),
        (
            _two_by_two(lambda a, b, i: 1.0 + len(a + b), replicates=1),
            (R.NO_RESIDUAL_DEGREES_OF_FREEDOM, (), ()),
        ),
        (
            _two_by_two(lambda a, b, i: 3.0 + i, block=lambda a, b: CONFOUNDED[a, b]),
            (R.RANK_DEFICIENT, ("A", "B"), ()),
        ),
    ],
    ids=["single level", "empty cell", "no residual", "block confounded with A x B"],
)
def test_a_design_that_cannot_be_fitted_is_refused_by_name(units, refused):
    refusal = _refusal(units)

    assert (refusal.reason, refusal.factors, refusal.levels) == refused


ONE = [_unit("u", {"A": "a"}, 1.0)]


@pytest.mark.parametrize(
    "call",
    [
        lambda: fit_study_effects([*ONE, _unit("u", {"A": "b"}, 2.0)], ("A",), Scale.RAW),
        lambda: fit_study_effects(ONE, ("A", "B"), Scale.RAW),
        lambda: fit_study_effects(ONE, (), Scale.RAW),
        lambda: fit_study_effects(ONE, ("A", "A"), Scale.RAW),
        lambda: _unit("u", {"A": "a"}, True),
        lambda: _unit("u", {"A": "a"}, "1.0"),
    ],
    ids=["repeated unit", "missing level", "no factor", "repeated factor", "boolean", "text"],
)
def test_a_malformed_call_raises(call):
    with pytest.raises(ValueError):
        call()
