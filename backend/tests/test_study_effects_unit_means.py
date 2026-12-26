"""Precision of centered, grouped, and split-plot observations."""

import math
from itertools import product

import pytest

from app.services.effects.fit import (
    Refusal,
    Scale,
    StudyEffects,
    StudyUnit,
    fit_payload,
    fit_study_effects,
)
from app.services.effects.fit.outliers import OutlierTest

pytestmark = pytest.mark.reference


def _one_factor(rows, scale, model):
    units = [
        StudyUnit(str(i), None, {"A": level}, values, True)
        for i, (level, values) in enumerate(rows)
    ]
    return fit_study_effects(units, ("A",), scale, model=model, test_level=0.05, power=0.8)


def _two_levels(rows, scale):
    result = _one_factor(rows, scale, model=None)
    assert isinstance(result, StudyEffects)
    return result


def test_integer_readings_use_the_same_precision_in_the_fit_and_pure_error():
    k = 2**53
    result = _two_levels([("a", [k]), ("a", [k + 1]), ("b", [k]), ("b", [k])], Scale.RAW)
    assert result.residual_sum_of_squares == 0
    assert result.fit_checks.pure_error.sum_of_squares == 0


@pytest.mark.parametrize("scale", [1.0, 2.0**-537])
def test_subnormal_residual_squares_preserve_the_outlier_decision(scale):
    rows = [
        ("a", [-1.3125 * scale]),
        ("a", [1.3125 * scale]),
        ("b", [0]),
        ("b", [0]),
        ("b", [15.5 * scale]),
    ]
    test = _two_levels(rows, Scale.RAW).outlier_test
    assert isinstance(test, OutlierTest)
    assert test.unit_id == "4"
    assert test.studentized_residual == pytest.approx(9.642435812860764, rel=1e-13)
    assert test.adjusted_p_value == pytest.approx(0.05292466566661158, rel=1e-12)
    assert not test.flagged


def test_the_response_origin_does_not_merge_adjacent_replicates():
    result = _two_levels([("a", [0.2]), ("b", [0.8]), ("b", [0.8000000000000002])], Scale.RAW)
    assert result.residual_sum_of_squares == pytest.approx(6.162975822039155e-33, rel=1e-12, abs=0)
    assert result.effects[0].standard_error > 0


@pytest.mark.parametrize(
    "copies, magnitude, probability",
    [(1, 2e154, 3.183098861837907e-155), (2, 3.265986323710904e154, 9.375e-310)],
)
def test_outlier_payload_when_the_squared_statistic_overflows(copies, magnitude, probability):
    rows = [("a", [2]), ("a", [2, 1]), ("b", [1e154])] + [("b", [2])] * copies
    result = _one_factor(rows, Scale.RAW, model="main_effects")
    assert isinstance(result, StudyEffects)
    names = {unit.unit_id: unit.unit_id for unit in result.units}
    test = fit_payload(result, {key: [] for key in names}, names, {"A": None}, {}).outlier_test
    assert test.kind == "tested"
    assert abs(test.studentized_residual) == pytest.approx(magnitude, rel=1e-12)
    assert test.p_value == pytest.approx(probability, rel=1e-12, abs=0)
    assert test.flagged


@pytest.mark.parametrize(
    "groups",
    [
        [[0], [1e-155], [1e154], [0]],
        [[1.7000000000000007e308], [1e-308], [1e-308, 1e154], [1e-308], [1], [1e-308]],
    ],
    ids=["studentized-residual", "residual-sum-of-squares"],
)
def test_unrepresentable_residual_statistics_withhold_the_fit(groups):
    rows = [(str(i // 2), group) for i, group in enumerate(groups)]
    result = _one_factor(rows, Scale.RAW, model="main_effects")
    assert isinstance(result, Refusal)
    assert result.reason == "non_finite_response"


def test_log_underflow_in_a_required_ratio_withholds_the_fit():
    rows = [("a", [1e200]), ("b", [1e-200])] * 2
    result = _one_factor(rows, Scale.LOG, model="main_effects")
    assert isinstance(result, Refusal)
    assert result.reason == "non_finite_response"


@pytest.mark.parametrize(
    "scale, first, pair, second",
    [(Scale.RAW, 0.2, [0.1, 0.3], [1.3]), (Scale.LOG, 1, [50, 0.02], [1, 1.21])],
)
def test_equal_recorded_group_means_do_not_introduce_scatter(scale, first, pair, second):
    result = _two_levels([("a", [first]), ("a", pair), ("b", second)], scale)
    assert result.residual_sum_of_squares == 0
    assert result.effects[0].standard_error == 0


def test_a_shared_large_group_mean_does_not_overflow_the_intercept():
    result = _two_levels([("a", [0, 1.7e308]), ("b", [8.5e307])] * 2, Scale.RAW)
    assert [margin.estimate for margin in result.margins] == [8.5e307, 8.5e307]
    assert result.effects[0].estimate == result.residual_sum_of_squares == 0


def test_group_cancellation_retains_the_represented_difference():
    result = _two_levels([("a", [1.0000000000000002e17, -1e17]), ("b", [10.0])] * 2, Scale.RAW)
    assert result.effects[0].estimate == 2
    assert result.effects[0].resolved


@pytest.mark.parametrize(
    "scale, values",
    [
        (Scale.LOG, [[1], [1.1], [1.1], [1.21]]),
        (Scale.RAW, [[0.9, 1.1], [1, 1.2], [1, 1.2], [1.1, 1.3]]),
    ],
)
def test_recorded_additivity_survives_a_change_of_units(scale, values):
    for multiplier in (1, 1000):
        units = [
            StudyUnit(
                str(i),
                None,
                {"A": str(i % 4 // 2), "B": str(i % 2)},
                [v * multiplier for v in group],
                True,
            )
            for i, group in enumerate(values * 2)
        ]
        result = fit_study_effects(
            units, ("A", "B"), scale, test_level=0.05, power=0.8, model="two_factor_interactions"
        )
        assert isinstance(result, StudyEffects)
        interaction = next(t for t in result.terms if t.factors == ("A", "B"))
        assert (interaction.sum_of_squares, interaction.p_value, interaction.resolved) == (
            0,
            1,
            False,
        )


@pytest.mark.parametrize("exponent", [0, 51, 52])
def test_an_exact_block_shift_preserves_a_one_unit_departure(exponent):
    units = [
        StudyUnit(
            str(i),
            str(b),
            {"A": str(a), "B": str(c)},
            [float(2**exponent * b + 4 * a + 7 * c + ((b, a, c) == (1, 0, 1)))],
            True,
        )
        for i, (b, a, c) in enumerate(product((0, 1), repeat=3))
    ]
    result = fit_study_effects(
        units, ("A", "B"), Scale.RAW, model="main_effects", test_level=0.05, power=0.8
    )
    assert isinstance(result, StudyEffects)
    assert result.residual_sum_of_squares == pytest.approx(0.5, rel=1e-12)


@pytest.mark.parametrize("factor", ["A", "B"])
def test_spread_in_one_stratum_cannot_erase_the_other_stratums_error(factor):
    large = [10**12, -(10**12), 10**12, -(10**12)]
    small = [0, 1, 2, 2]
    means, shifts = (small, large) if factor == "A" else (large, small)
    units = [
        StudyUnit(
            str(i),
            None,
            {"A": str(i // 4), "B": str(i % 2)},
            [means[i // 2] + (-1) ** i * shifts[i // 2]],
            True,
            whole_plot_label=str(i // 2),
        )
        for i in range(8)
    ]
    result = fit_study_effects(
        units,
        ("A", "B"),
        Scale.RAW,
        model="main_effects",
        test_level=0.05,
        power=0.8,
        factor_strata={"A": "whole_plot", "B": "sub_plot"},
    )
    assert isinstance(result, StudyEffects)
    assert result.whole_plot_error is not None
    effect = next(e for e in result.effects if e.factor == factor)
    term = next(t for t in result.terms if t.factors == (factor,))
    if factor == "A":
        assert result.whole_plot_error.sum_of_squares == pytest.approx(1)
        assert effect.standard_error == pytest.approx(0.5)
        assert term.f_statistic == pytest.approx(9)
    else:
        assert result.residual_sum_of_squares == pytest.approx(5.5)
        assert effect.standard_error == pytest.approx(0.9574271077563381)
        assert term.f_statistic == pytest.approx(6.818181818181818)
    assert not term.resolved and not effect.resolved


@pytest.mark.parametrize("offset", [0, 1000, -1000])
@pytest.mark.parametrize("perturb", [False, True])
def test_group_cancellation_uses_each_members_recorded_precision(offset, perturb):
    rows = [
        ("a", [16.3, -1.3]),
        ("a", [87.0, -72.0]),
        ("a", [-18.7, 33.7]),
        ("b", [16.4, -1.2]),
        ("b", [87.1, -71.9]),
        ("b", [-18.6, 33.8]),
    ]
    shifted = [(level, [round(offset + x, 1) for x in readings]) for level, readings in rows]
    if perturb:
        values = shifted[4][1]
        values[0] = math.nextafter(values[0], math.inf)
    result = _two_levels(shifted, Scale.RAW)
    assert (result.residual_sum_of_squares > 0) is perturb
    assert (result.effects[0].standard_error > 0) is perturb
    assert result.effects[0].estimate == pytest.approx(0.1, abs=1e-12)


@pytest.mark.parametrize(
    "large, exact", [(1.0000000000000002e17, 10.0), (1.000000000000001e17, 50.0)]
)
def test_integer_cancellation_does_not_override_represented_scatter(large, exact):
    result = _two_levels([("a", [large, -1e17]), ("a", [exact]), ("b", [90.0])], Scale.RAW)
    assert result.residual_sum_of_squares == pytest.approx(2.0)


@pytest.mark.parametrize("departure, extra, rss", [(0, 0, 0), (1, 0, 7 / 12), (1, 9, 287 / 6)])
@pytest.mark.parametrize("reverse", [False, True])
def test_three_block_replicate_variation_survives_the_response_floor(
    departure, extra, rss, reverse
):
    # Each diagonal of the residual projector is 7/12. The two displaced
    # observations are in different blocks and agree on just one factor,
    # so the off-diagonal between them is zero.
    units = []
    for block, a, c in product(range(3), range(2), range(2)):
        value = 2**51 * block + 40 * a + 70 * c
        if (block, a, c) == (1, 0, 1):
            value += departure
        if (block, a, c) == (2, 1, 1):
            value += extra
        units.append(
            StudyUnit(
                f"{block}{a}{c}", str(block), {"A": str(a), "C": str(c)}, [float(value)], True
            )
        )
    result = fit_study_effects(
        units[::-1] if reverse else units,
        ("A", "C"),
        Scale.RAW,
        model="main_effects",
        test_level=0.05,
        power=0.8,
    )
    assert isinstance(result, StudyEffects)
    assert result.residual_sum_of_squares == pytest.approx(rss, rel=1e-12, abs=0)
    if extra:
        assert isinstance(result.outlier_test, OutlierTest)
        assert result.outlier_test.unit_id == "211"
        assert result.outlier_test.studentized_residual == pytest.approx(
            22.0454076850486, rel=1e-12
        )


@pytest.mark.parametrize("group, expected", [([-1.0, 3.0, 1.0], 1.0), ([-2.0, 2.0, 1.0], 1 / 3)])
def test_identical_unit_means_leave_only_an_intercept_on_weak_columns(group, expected):
    units = [
        StudyUnit(f"{block}{i}{copy}", str(block), {"A": str(i), "C": c}, group, True)
        for block in range(2)
        for i, c in enumerate(("0", "1.0000000001", "2", "3"))
        for copy in range(2)
    ]
    result = fit_study_effects(
        units,
        ("A", "C"),
        Scale.RAW,
        model="main_effects",
        test_level=0.05,
        power=0.8,
        declared_numeric=("A", "C"),
    )
    assert isinstance(result, StudyEffects)
    assert result.residual_sum_of_squares == 0
    assert all(t.p_value == 1 and not t.resolved for t in result.terms)
    assert all(e.estimate == 0 and not e.resolved for e in result.effects)
    assert all(m.estimate == expected for m in result.margins)


def test_equal_reported_means_can_still_have_a_nonzero_replicate_difference():
    group = [-1.0, 3.0, 1.0]
    result = _two_levels(
        [("a", group), ("a", [-1.0, 3.0, 1.0000000000000002]), ("b", group)], Scale.RAW
    )
    assert all(unit.response == 1.0 for unit in result.units)
    assert result.residual_sum_of_squares == pytest.approx(2.7391003653507353e-33, rel=1e-12, abs=0)
