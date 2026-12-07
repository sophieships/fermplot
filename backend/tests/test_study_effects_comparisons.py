"""Independent reference cases for adjusted Effects comparisons."""

import math
from dataclasses import replace

import numpy as np
import pytest
from scipy.stats import multivariate_t, studentized_range

from app.core.response_objective import ResponseObjective
from app.services.study_effects import Scale, StudyEffects, fit_study_effects
from app.services.study_effects_contrasts import ComparisonPlan
from app.services.study_effects_critical_values import ComparisonBudget, ComparisonCriticals
from app.services.study_effects_design import CellBudgetExceeded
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
    criticals = [(row.high - row.estimate) / row.standard_error for row in result.effects]
    # Reference uses the one-way variances 1/n and averages four seeded CDFs at 10⁶ points each.
    assert criticals == pytest.approx([2.74316981] * 7, abs=1e-4)


def test_large_signed_product_family_matches_an_independent_integral():
    loadings = np.repeat([-0.85, 0.85], [249, 250])
    shape = np.outer(loadings, loadings)
    np.fill_diagonal(shape, 1)
    batch = ComparisonCriticals(1, 0.05)
    family = batch.admit(shape, one_sided=True)

    assert family is not None
    assert batch.critical(family) == pytest.approx(34.6476075237, abs=1e-7)


def test_an_expensive_product_family_is_refused():
    loadings = np.r_[np.linspace(-0.99999, -0.9, 250), np.linspace(0.9, 0.9999, 249)]
    shape = np.outer(loadings, loadings)
    np.fill_diagonal(shape, 1)

    assert ComparisonCriticals(1, 0.05).admit(shape, one_sided=True) is None


def test_a_read_reuses_its_critical_value_through_process_cache_eviction(monkeypatch):
    shape = np.array([[1.0, 0.2, 0.3], [0.2, 1.0, -0.1], [0.3, -0.1, 1.0]])
    budget = ComparisonBudget()
    first = ComparisonCriticals(12, 0.05, budget)
    family = first.admit(shape, one_sided=False)
    assert family is not None
    first.charge_response()
    critical = first.critical(family)

    monkeypatch.setattr(studentized_range, "ppf", lambda *args: 4.0)
    for count in range(2, 802):
        other_read = ComparisonCriticals(10_001, 0.05)
        assert other_read.admit_tukey(count)
        other_read.tukey_critical(count)

    def unexpected_integration(*args, **kwargs):
        pytest.fail("A charged family was integrated a second time in the same read.")

    monkeypatch.setattr(multivariate_t, "cdf", unexpected_integration)
    second = ComparisonCriticals(12, 0.05, budget)
    family = second.admit(shape, one_sided=False)
    assert family is not None
    assert second.critical(family) == critical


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
def test_balanced_hsu_separates_the_best_when_tukey_kramer_does_not(objective, sign, expected):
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
        comparisons=ComparisonPlan(objective=objective),
    )
    assert isinstance(fit, StudyEffects)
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
    assert all(effect.adjustment == "pointwise" for effect in result.effects)
    if exact:
        assert all(effect.low == effect.estimate == effect.high for effect in result.effects)
    else:
        (effect,) = result.effects
        assert (effect.level, effect.reference, effect.best_vs_runner_up) == ("b", "a", True)
        assert (effect.low, effect.high) == pytest.approx((-4.08486984, 8.08486984))


def test_exact_tied_best_levels_keep_the_neutral_endpoint():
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
    assert {e.level: (round(e.low, 8), e.high, e.best_call) for e in fit.effects} == {
        "a": (-1, 0, "not_best"),
        "b": (0, 0, "could_be_best"),
        "c": (0, 0, "could_be_best"),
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


@pytest.mark.core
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


def test_central_composite_dunnett_critical_value_matches_the_exact_integral():
    fit = _central_composite_fit(ComparisonPlan(controls={"A": "1.95"}))

    critical = [
        (e.high - e.estimate) / e.standard_error for e in fit.effects if e.adjustment == "dunnett"
    ]
    assert len(critical) == 4
    assert critical == pytest.approx([2.86837] * 4, abs=0.004)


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
        (e.high - e.estimate) / e.standard_error for e in fit.effects if e.adjustment == "dunnett"
    ]
    assert critical == pytest.approx([2.22817728] * 2, abs=1e-5)
