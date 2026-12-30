"""Independent reference cases for adjusted Effects comparisons."""

import math
from dataclasses import replace

import numpy as np
import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit.contrasts import ComparisonPlan
from app.services.effects.fit.critical_values import ComparisonCriticals
from app.services.effects.fit.design import CellBudgetExceeded
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.result import Scale, StudyEffects
from tests.test_study_effects import _one_way_units, _unit
from tests.test_study_effects_reference import _fixture


@pytest.mark.parametrize(("df", "one_sided", "two_sided"), [(12, 2.11, 2.50), (40, 1.97, 2.29)])
def test_dunnett_1955_tables_1a_and_2a_at_half_correlation(df, one_sided, two_sided):
    shape = np.array([[1.0, 0.5], [0.5, 1.0]])
    batch = ComparisonCriticals(df, 0.05)
    for sidedness, expected in [(True, one_sided), (False, two_sided)]:
        family = batch.admit(shape, one_sided=sidedness)
        assert family is not None
        assert round(batch.critical(family), 2) == expected


def test_unbalanced_dunnett_matches_high_precision_multivariate_t():
    units = [
        _unit(f"{level}-{i}", {"A": level}, mean + i / 3)
        for level, mean, count in zip(
            "abcdefgh", range(1, 9), (6, 2, 3, 4, 5, 8, 9, 11), strict=True
        )
        for i in range(count)
    ]
    result = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(controls={"A": "a"}),
    )

    assert isinstance(result, StudyEffects)
    criticals = [
        (row.high - row.estimate) / row.standard_error
        for row in result.effects
        if row.high is not None and row.standard_error is not None
    ]
    # Reference uses the one-way variances 1/n and averages four seeded CDFs at 10⁶ points each.
    assert criticals == pytest.approx([2.74316981] * 7, abs=1e-4)


def _blocked_comparisons(b, plan):
    groups = {"a": ((0,), (0,)), "b": ((b,), ()), "c": ((), (-5,)), "d": ((-4, -6), (-4, -6))}
    units = [
        _unit(f"{level}-{block}-{i}", {"A": level}, value, block=str(block))
        for level, blocks in groups.items()
        for block, values in enumerate(blocks, start=1)
        for i, value in enumerate(values)
    ]
    fit = fit_study_effects(units, ("A",), Scale.RAW, test_level=0.05, power=0.8, comparisons=plan)
    assert isinstance(fit, StudyEffects)
    return {e.level: e for e in fit.effects if e.factor == "A"}


@pytest.mark.reference
def test_blocked_dunnett_keeps_zero_inside_the_interval_at_the_detection_boundary():
    effects = _blocked_comparisons(6.452495, ComparisonPlan(controls={"A": "a"}))

    effect = effects["b"]
    assert effect.resolution_threshold / effect.standard_error == pytest.approx(
        4.32846584657, abs=1e-10
    )
    assert effect.resolution_threshold == pytest.approx(6.452495914144, abs=1e-10)
    assert effect.detectable_effect == pytest.approx(8.368496093776, abs=1e-10)
    assert (effect.low, effect.high) == pytest.approx((-0.000000914144, 12.904990914144), abs=1e-10)
    assert not effect.resolved


@pytest.mark.reference
def test_blocked_hsu_matches_the_one_sided_quantile_before_clipping():
    effects = _blocked_comparisons(5.0, ComparisonPlan(objective=ResponseObjective.MAXIMIZE))

    runner_up = effects["a"]
    assert runner_up.high == pytest.approx(0.01287956538, abs=1e-10)
    assert (runner_up.high - runner_up.estimate) / runner_up.standard_error == pytest.approx(
        3.36274184136, abs=1e-10
    )
    assert runner_up.best_call == "could_be_best" and not runner_up.resolved


@pytest.mark.reference
def test_blocked_hsu_excludes_the_runner_up_at_its_one_sided_boundary():
    effects = _blocked_comparisons(5.01291, ComparisonPlan(objective=ResponseObjective.MAXIMIZE))

    best, runner_up = effects["b"], effects["a"]
    assert best.low == 0 < best.high
    assert best.best_call == "best" and best.resolved
    assert runner_up.low < 0 == runner_up.high
    assert runner_up.best_call == "not_best" and runner_up.resolved


@pytest.mark.reference
@pytest.mark.parametrize(
    ("epsilon", "one_sided", "expected"),
    [
        (1e-6, False, 3.563989232952),
        (1e-10, True, 2.953116089569),
        (0, False, 3.563988770215),
        (0, True, 2.953116089545),
    ],
)
def test_nearly_planar_dunnett_matches_spherical_integration(epsilon, one_sided, expected):
    # The reference integrates the F(3, 4) radial tail over spherical regions of constant winner.
    shape = np.array([[1, 0.5, -0.5], [0.5, 1, 0.5], [-0.5, 0.5, 1]])
    batch = ComparisonCriticals(4, 0.05)
    family = batch.admit((1 - epsilon) * shape + epsilon * np.eye(3), one_sided=one_sided)

    assert family is not None
    assert batch.critical(family) == pytest.approx(expected, abs=1e-10)


@pytest.mark.reference
@pytest.mark.parametrize(
    ("one_sided", "expected"), [(False, 3.641989660851), (True, 3.049465478930)]
)
def test_dunnett_matches_spherical_integration_with_a_dominant_negative_correlation(
    one_sided, expected
):
    shape = np.array([[1, -0.6, 0.3], [-0.6, 1, 0.2], [0.3, 0.2, 1]])
    batch = ComparisonCriticals(4, 0.05)
    family = batch.admit(shape, one_sided=one_sided)

    assert family is not None
    assert batch.critical(family) == pytest.approx(expected, abs=1e-10)


@pytest.mark.reference
def test_trivariate_upper_tail_can_reach_the_union_bound_to_rounding_precision():
    shape = np.full((3, 3), -0.499)
    np.fill_diagonal(shape, 1.0)
    batch = ComparisonCriticals(1_000_000, 1e-5)
    family = batch.admit(shape, one_sided=True)

    assert family is not None
    assert batch.critical(family) == pytest.approx(4.504086211439, abs=1e-10)


@pytest.mark.reference
@pytest.mark.parametrize(("sign", "expected"), [(1, 1.782287555649), (-1, 2.178812829663)])
def test_numerically_collinear_families_respect_the_direction_of_each_contrast(sign, expected):
    angles = np.array([0, 0.0000016, 0])
    shape = np.cos(angles[:, None] - angles) * np.outer([1, sign, 1], [1, sign, 1])
    batch = ComparisonCriticals(12, 0.05)
    family = batch.admit(shape, one_sided=True)

    assert family is not None
    assert batch.critical(family) == pytest.approx(expected, abs=1e-9)


@pytest.mark.reference
def test_repeated_direction_allows_a_negative_one_sided_quantile():
    # For two orthogonal directions and df = 2, P(max ≤ −1) = 1/4 − 1/(3√3).
    batch = ComparisonCriticals(2, 0.75 + 1 / (3 * math.sqrt(3)))
    family = batch.admit(np.array([[1, 1, 0], [1, 1, 0], [0, 0, 1.0]]), one_sided=True)

    assert family is not None
    assert batch.critical(family) == pytest.approx(-1.0, abs=1e-10)


@pytest.mark.reference
def test_nearly_opposite_contrasts_retain_the_cauchy_tail_overlap():
    # At df = 1 the angular integral has primitive asin(sin(θ) / √(1 + c²)).
    batch = ComparisonCriticals(1, 0.05)
    family = batch.admit(np.array([[1, -0.999999], [-0.999999, 1]]), one_sided=True)

    assert family is not None
    assert batch.critical(family) == pytest.approx(12.706203138061, abs=1e-10)


@pytest.mark.reference
def test_hsu_with_a_nearly_confounded_covariate_keeps_the_middle_level_in_contention():
    units = [
        _unit(f"{i}-{j}", {"A": str(i), "X": str(200 * i + j)}, value)
        for i in range(3)
        for j, value in enumerate((1, -1, -1, 1))
    ]
    fit = fit_study_effects(
        units,
        ("A", "X"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="main_effects",
        declared_numeric={"X"},
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE),
    )

    assert isinstance(fit, StudyEffects)
    middle = next(e for e in fit.effects if e.factor == "A" and e.level == "1")
    assert middle.high == pytest.approx(145.85817950193, abs=1e-8)
    assert middle.low is not None and middle.low < 0
    assert middle.best_call == "could_be_best" and not middle.resolved


@pytest.mark.reference
@pytest.mark.parametrize(
    ("levels", "slope", "upper", "call"),
    [
        ((3, 7, 0, 5, 6, 1, 2, 4), 7.0975, 0.002734416299, "could_be_best"),
        ((1, 3, 2, 4, 7, 9, 5, 6, 0, 8), 14.9546, 0.016884788560, "could_be_best"),
        ((5, 12, 10, 7, 3, 9, 4, 6, 0, 8, 11, 1, 2, 13), 7.8828, 0.0, "not_best"),
    ],
)
def test_quadratic_hsu_calls_match_the_planar_integral_for_the_second_factor(
    levels, slope, upper, call
):
    units = [
        _unit(f"u{i}", {"A": str(i), "B": str(b)}, i**3 + slope * b) for i, b in enumerate(levels)
    ]
    fit = fit_study_effects(
        units,
        ("A", "B"),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        model="full_quadratic",
        declared_numeric={"A", "B"},
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE),
    )

    assert isinstance(fit, StudyEffects)
    effect = next(e for e in fit.effects if e.factor == "B" and e.level == "0")
    assert effect.low is not None and effect.low < 0
    assert effect.high == pytest.approx(upper, abs=1e-8)
    assert effect.best_call == call
    assert effect.resolved == (call == "not_best")


def test_large_signed_product_family_matches_an_independent_integral():
    loadings = np.repeat([-0.85, 0.85], [249, 250])
    shape = np.outer(loadings, loadings)
    np.fill_diagonal(shape, 1)
    batch = ComparisonCriticals(1, 0.05)
    family = batch.admit(shape, one_sided=True)

    assert family is not None
    assert batch.critical(family) == pytest.approx(34.6476075237, abs=1e-7)


@pytest.mark.parametrize(
    ("counts", "expected", "tolerance"),
    [
        (
            [(1, 3), (3, 2), (1, 6), (4, 2), (1, 2), (3, 5)],
            {
                0: 2.32073368,
                1: 2.34620125,
                2: 2.37718167,
                3: 2.36156460,
                4: 2.28030316,
                5: 2.39747578,
            },
            8e-4,
        ),
        (
            [
                (1, 3),
                (3, 2),
                (1, 6),
                (4, 2),
                (1, 2),
                (3, 5),
                (5, 2),
                (2, 6),
                (11, 1),
                (2, 7),
                (4, 1),
                (1, 8),
            ],
            {0: 2.45559802, 1: 2.49489835, 6: 2.54028504, 11: 2.56618138},
            0.004,
        ),
    ],
    ids=["integrated", "shared-simulation"],
)
def test_hsu_families_match_multivariate_t_for_unbalanced_blocks(counts, expected, tolerance):
    basis = np.eye(len(counts) + 1)
    design = np.array(
        [
            basis[level] + block * basis[-1]
            for level, block_counts in enumerate(counts)
            for block, count in enumerate(block_counts)
            for _ in range(count)
        ]
    )
    means = basis[:-1].copy()
    means[:, -1] = 0.5
    rows = np.linalg.cholesky(means @ np.linalg.solve(design.T @ design, means.T))

    shapes = []
    for i, row in enumerate(rows):
        contrasts = np.delete(rows - row, i, axis=0)
        standardized = contrasts / np.linalg.norm(contrasts, axis=1, keepdims=True)
        shapes.append(standardized @ standardized.T)
    batch = ComparisonCriticals(len(design) - len(basis), 0.05)
    families = batch.admit_hsu(shapes, rows)

    # Reference roots average four seeded multivariate t CDFs at 10⁶ points each.
    assert families is not None
    criticals = batch.hsu_criticals(families)
    assert {i: criticals[i] for i in expected} == pytest.approx(expected, abs=tolerance)


@pytest.mark.parametrize(
    ("scale", "control", "adjustment", "expected"),
    [
        (
            Scale.RAW,
            {},
            "tukey_kramer",
            {
                ("10", "5"): (0.48788073, 2.17878594),
                ("20", "5"): (2.09793324, 3.70206676),
                ("20", "10"): (0.85931027, 2.27402306),
            },
        ),
        (
            Scale.RAW,
            {"A": "10"},
            "dunnett",
            {("5", "10"): (-2.12335351, -0.54331315), ("20", "10"): (0.90568836, 2.22764497)},
        ),
        (
            Scale.LOG,
            {},
            "tukey_kramer",
            {
                ("10", "5"): (1.21669285, 1.71095933),
                ("20", "5"): (1.67190021, 2.310315),
                ("20", "10"): (1.18111733, 1.57096991),
            },
        ),
    ],
)
def test_adjusted_intervals_match_independent_unequal_group_references(
    scale, control, adjustment, expected
):
    fit = fit_study_effects(
        _one_way_units(),
        ("A",),
        scale,
        test_level=0.05,
        power=0.80,
        comparisons=ComparisonPlan(controls=control),
    )
    assert isinstance(fit, StudyEffects)
    assert {effect.adjustment for effect in fit.effects} == {adjustment}
    assert {(e.level, e.reference): e.low for e in fit.effects} == pytest.approx(
        {pair: low for pair, (low, _) in expected.items()}, abs=2e-4
    )
    assert {(e.level, e.reference): e.high for e in fit.effects} == pytest.approx(
        {pair: high for pair, (_, high) in expected.items()}, abs=2e-4
    )
    assert all(e.resolved for e in fit.effects)
    if scale is Scale.RAW and not control:
        first = fit.effects[0]
        assert first.resolution_threshold == pytest.approx(0.84545261)
        assert first.detectable_effect == pytest.approx(1.11639072)


@pytest.mark.parametrize(
    ("objective", "best", "runner_up"),
    [(ResponseObjective.MAXIMIZE, "3", "1.5"), (ResponseObjective.MINIMIZE, "5", "0.5")],
)
def test_methanol_setpoint_comparisons_lead_with_the_observed_best(objective, best, runner_up):
    values = {
        "0.5": [1.1, 1.2, 1.3],
        "1.5": [2.2, 2.5, 2.2],
        "3": [2.5, 2.4, 2.6],
        "5": [0.9, 1.0, 1.1],
    }
    units = [
        _unit(f"{level}-{week}", {"Methanol setpoint": level}, value, block=str(week))
        for level, replicates in values.items()
        for week, value in enumerate(replicates, start=1)
    ]
    fit = fit_study_effects(
        units,
        ("Methanol setpoint",),
        Scale.RAW,
        test_level=0.05,
        power=0.80,
        declared_numeric={"Methanol setpoint"},
        comparisons=ComparisonPlan(objective=objective),
    )
    assert isinstance(fit, StudyEffects)
    assert len(fit.units) == 12
    assert fit.best_levels == {"Methanol setpoint": best}
    lead = fit.effects[0]
    assert (lead.level, lead.reference, lead.priority, lead.best_call) == (
        best,
        runner_up,
        "primary",
        "could_be_best",
    )
    assert {e.level for e in fit.effects if e.factor == "Methanol setpoint"} == values.keys()


@pytest.fixture
def unequal_four_levels():
    groups = {
        "a": (3.1, 2.9),
        "b": (4.0, 4.4, 4.6),
        "c": (6.0, 5.5, 6.3, 5.8),
        "d": (5.0, 5.4, 4.7, 5.1, 5.3),
    }
    return [
        _unit(f"{level}{i}", {"A": level}, value)
        for level, values in groups.items()
        for i, value in enumerate(values)
    ]


@pytest.mark.parametrize(
    ("controls", "expected"),
    [
        (
            {},
            {
                ("b", "a"): (0.52069826, 2.14596840),
                ("c", "a"): (2.12906668, 3.67093332),
                ("c", "b"): (0.88676739, 2.24656595),
                ("d", "a"): (1.35520766, 2.84479234),
                ("d", "b"): (0.11655861, 1.41677472),
                ("d", "c"): (-1.39716238, -0.20283762),
            },
        ),
        (
            {"A": "b"},
            {
                ("a", "b"): (-2.06369317, -0.60297350),
                ("c", "b"): (0.95560379, 2.17772955),
                ("d", "b"): (0.18237880, 1.35095454),
            },
        ),
    ],
)
def test_four_unequal_groups_match_independent_intervals(unequal_four_levels, controls, expected):
    result = fit_study_effects(
        unequal_four_levels,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(controls=controls),
    )
    assert isinstance(result, StudyEffects)
    assert len(result.effects) == len(expected)
    for effect in result.effects:
        assert (effect.low, effect.high) == pytest.approx(
            expected[effect.level, effect.reference], abs=5e-5 if controls else 1e-8
        )


@pytest.mark.parametrize(
    ("scale", "expected"),
    [
        (
            Scale.RAW,
            [
                (-3.0741, 0),
                (-1.6706, 0),
                (-0.0838, 0.8402),
                (-0.8402, 0.0838),
            ],
        ),
        (
            Scale.LOG,
            [
                (0.4851, 1),
                (0.7100, 1),
                (0.9768, 1.1805),
                (0.8471, 1.0238),
            ],
        ),
    ],
)
def test_hsu_matches_one_sided_dunnett_intervals_for_unequal_groups(
    unequal_four_levels, scale, expected
):
    units = [
        replace(unit, responses=(unit.responses[0] - 0.42,)) if unit.levels["A"] == "c" else unit
        for unit in unequal_four_levels
    ]
    fit = fit_study_effects(
        units,
        ("A",),
        scale,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE),
    )
    assert isinstance(fit, StudyEffects)
    by_level = {e.level: e for e in fit.effects}
    for level, bounds in zip("abcd", expected, strict=True):
        effect = by_level[level]
        assert (effect.low, effect.high) == pytest.approx(bounds, abs=1e-4)
    assert by_level["a"].best_call == "not_best"
    assert by_level["c"].best_call == by_level["d"].best_call == "could_be_best"
    assert not by_level["c"].resolved
    assert all(e.adjustment == "hsu" for e in fit.effects)


@pytest.mark.parametrize("objective_type", [str, ResponseObjective])
@pytest.mark.parametrize(
    ("objective", "sign", "expected"),
    [
        (
            ResponseObjective.MAXIMIZE,
            1,
            [(-2.8976, 0), (-1.8976, 0), (0, 0.8976), (-0.8976, 0)],
        ),
        (
            ResponseObjective.MINIMIZE,
            -1,
            [(0, 2.8976), (0, 1.8976), (-0.8976, 0), (0, 0.8976)],
        ),
    ],
)
def test_balanced_hsu_separates_the_best_when_tukey_kramer_does_not(
    objective_type, objective, sign, expected
):
    units = [
        _unit(f"{level}{i}", {"A": level}, sign * (mean + error))
        for level, mean in zip("abcd", (3, 4, 5.48, 5), strict=True)
        for i, error in enumerate((-0.3, -0.1, 0.1, 0.3))
    ]
    fit = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(objective=objective_type(objective)),
    )
    assert isinstance(fit, StudyEffects)
    assert fit.best_levels == {"A": "c"}
    lead = fit.effects[0]
    assert (lead.level, lead.reference, lead.priority, lead.best_call) == (
        "c",
        "d",
        "primary",
        "best",
    )
    assert lead.resolved
    by_level = {e.level: e for e in fit.effects}
    for level, bounds in zip("abcd", expected, strict=True):
        effect = by_level[level]
        assert (effect.low, effect.high) == pytest.approx(bounds, abs=1e-4)
    assert by_level["d"].best_call == "not_best"

    tukey = fit_study_effects(units, ("A",), Scale.RAW, test_level=0.05, power=0.8)
    assert isinstance(tukey, StudyEffects)
    runner_up = next(e for e in tukey.effects if (e.level, e.reference) == ("d", "c"))
    assert runner_up.low is not None and runner_up.high is not None
    assert runner_up.low < 0 < runner_up.high
    assert not runner_up.resolved


@pytest.mark.parametrize("question", [None, "difference_from_control"])
def test_runner_up_control_appears_once_with_the_dunnett_interval(question):
    groups = {
        "25": (1.0, 1.2, 1.1),
        "30": (2.0, 2.3, 2.1),
        "33": (1.9, 2.2, 2.0),
        "37": (2.6, 2.9, 2.7),
    }
    units = [
        _unit(f"{level}-{i}", {"Temperature": level}, value)
        for level, values in groups.items()
        for i, value in enumerate(values)
    ]
    result = fit_study_effects(
        units,
        ("Temperature",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan({"Temperature": "30"}, ResponseObjective.MAXIMIZE, question),
    )
    assert isinstance(result, StudyEffects)
    assert [(e.level, e.reference) for e in result.effects] == [
        ("37", "30"),
        ("25", "30"),
        ("33", "30"),
    ]
    lead = result.effects[0]
    assert (lead.adjustment, lead.priority, lead.best_vs_runner_up, lead.resolved) == (
        "dunnett",
        "primary",
        True,
        True,
    )
    assert (lead.estimate, lead.low, lead.high) == pytest.approx(
        (0.6, 0.26756506, 0.93243494), abs=2e-4
    )


def test_forty_one_way_levels_are_compared_with_the_best():
    units = [
        _unit(f"{level}-{i}", {"A": f"Level {level:02}"}, 3 + level / 40 + i / 8)
        for level in range(40)
        for i in range(2)
    ]
    fit = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE),
    )
    assert isinstance(fit, StudyEffects)
    assert fit.best_levels == {"A": "Level 39"}
    assert [effect.adjustment for effect in fit.effects] == ["hsu"] * 40


@pytest.mark.parametrize("controls", [{}, {"A": "a"}])
@pytest.mark.parametrize("exact", [False, True])
def test_single_contrast_and_exact_fit_intervals_are_pointwise(controls, exact):
    groups = {"a": (1, 1), "b": (2, 2), "c": (3, 3)} if exact else {"a": (1, 3), "b": (3, 5)}
    units = [
        _unit(f"{level}-{i}", {"A": level}, value)
        for level, values in groups.items()
        for i, value in enumerate(values)
    ]
    result = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(controls, None if exact else ResponseObjective.MAXIMIZE),
    )
    assert isinstance(result, StudyEffects)
    if exact:
        assert "no_measurable_residual_variation" in result.warnings
        assert all(
            effect.adjustment is None
            and effect.low is None
            and effect.high is None
            and effect.resolved is None
            for effect in result.effects
        )
    else:
        assert all(effect.adjustment == "pointwise" for effect in result.effects)
        (effect,) = result.effects
        assert (effect.level, effect.reference, effect.best_vs_runner_up) == ("b", "a", True)
        assert (effect.low, effect.high) == pytest.approx((-4.08486984, 8.08486984))


def test_exact_tied_best_levels_withhold_hsu_intervals():
    units = [
        _unit(f"{level}{i}", {"A": level}, value)
        for level, value in zip("abc", (1, 2, 2), strict=True)
        for i in range(2)
    ]
    fit = fit_study_effects(
        units,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=ComparisonPlan(objective=ResponseObjective.MAXIMIZE),
    )
    assert isinstance(fit, StudyEffects)
    assert "no_measurable_residual_variation" in fit.warnings
    assert {e.level: (e.low, e.high, e.best_call) for e in fit.effects} == {
        "a": (None, None, None),
        "b": (None, None, None),
        "c": (None, None, None),
    }
    assert {e.level: e.estimate for e in fit.effects} == {
        "a": pytest.approx(-1.0, abs=1e-12),
        "b": pytest.approx(0.0, abs=1e-12),
        "c": pytest.approx(0.0, abs=1e-12),
    }


@pytest.mark.parametrize(("controls", "budget"), [({}, 8), ({"A": "b"}, 8), ({"A": "d"}, 7)])
def test_output_budget_charges_only_reported_contrasts(unequal_four_levels, controls, budget):
    plan = ComparisonPlan(controls, ResponseObjective.MAXIMIZE)
    fit = fit_study_effects(
        unequal_four_levels,
        ("A",),
        Scale.RAW,
        test_level=0.05,
        power=0.8,
        comparisons=plan,
        max_cells=budget,
    )
    assert isinstance(fit, StudyEffects)
    assert len(fit.cells) + len(fit.effects) == budget
    assert (fit.effects[0].level, fit.effects[0].reference) == ("c", "d")
    with pytest.raises(CellBudgetExceeded):
        fit_study_effects(
            unequal_four_levels,
            ("A",),
            Scale.RAW,
            test_level=0.05,
            power=0.8,
            comparisons=plan,
            max_cells=budget - 1,
        )


def _central_composite_fit(comparisons):
    inputs = _fixture("E2")["inputs"]
    factors = [factor["name"] for factor in inputs["factors"]]
    units = [
        _unit(
            row["id"],
            dict(zip(factors, row["levels"], strict=True)),
            row["response"],
            block=row["block"],
        )
        for row in inputs["units"]
    ]
    fit = fit_study_effects(
        units,
        factors,
        Scale.RAW,
        test_level=0.05,
        power=0.80,
        declared_numeric=set(factors),
        comparisons=comparisons,
    )
    assert isinstance(fit, StudyEffects)
    return fit


@pytest.mark.reference
@pytest.mark.parametrize(
    ("objective", "best"),
    [
        (ResponseObjective.MAXIMIZE, {"A": "3.78847763108502350", "B": "0.35"}),
        (ResponseObjective.MINIMIZE, {"A": "0.11152236891497650", "B": "-2.19558441227157100"}),
    ],
)
def test_central_composite_levels_are_compared_with_the_best(objective, best):
    fit = _central_composite_fit(ComparisonPlan(objective=objective))

    assert fit.best_levels == best
    assert {e.adjustment for e in fit.effects if e.factor} == {"hsu"}


@pytest.mark.reference
def test_central_composite_dunnett_critical_value_matches_the_exact_integral():
    fit = _central_composite_fit(ComparisonPlan(controls={"A": "1.95"}))

    critical = [
        (e.high - e.estimate) / e.standard_error
        for e in fit.effects
        if e.adjustment == "dunnett" and e.high is not None and e.standard_error is not None
    ]
    assert len(critical) == 4
    assert critical == pytest.approx([2.868369896444] * 4, abs=1e-10)


def test_an_ill_conditioned_full_rank_family_keeps_the_integrated_critical_value():
    gap = 3e-5
    points = [
        (-1, -gap),
        (-1, gap),
        (1, -gap),
        (1, gap),
        (0, -1),
        (0, 1),
        (0, gap - 1),
        (0, 1 - gap),
    ]
    units = [
        _unit(f"{index}-{repeat}", {"X": str(x), "Y": f"{y:.9f}"}, 5 + math.sin(index + 3 * repeat))
        for index, (x, y) in enumerate(points)
        for repeat in range(2)
    ]
    fit = fit_study_effects(
        units,
        ("X", "Y"),
        Scale.RAW,
        test_level=0.05,
        power=0.80,
        model="full_quadratic",
        declared_numeric={"X", "Y"},
        comparisons=ComparisonPlan(controls={"X": "0"}),
    )
    assert isinstance(fit, StudyEffects)

    critical = [
        (e.high - e.estimate) / e.standard_error
        for e in fit.effects
        if e.adjustment == "dunnett" and e.high is not None and e.standard_error is not None
    ]
    assert critical == pytest.approx([2.22817728] * 2, abs=1e-5)
