"""The study effects model against published analyses and an independent fit.

The published tables are Montgomery, Design and Analysis of Experiments, the battery
life experiment and the target detection experiment run in blocks of operators, and Box,
Hunter and Hunter, Statistics for Experimenters, the penicillin yield experiment.
Expected numbers are the printed ones, to the printed precision.
The outlier test references come from statsmodels OLSInfluence and OLSResults.outlier_test.
"""

from itertools import product

import numpy as np
import pytest

from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.model import (
    fit_study_effects,
)
from app.services.effects.fit.outliers import OutlierTest
from app.services.effects.fit.result import Scale, StudyEffects

BATTERY = {
    ("1", "15"): (130, 155, 74, 180),
    ("1", "70"): (34, 40, 80, 75),
    ("1", "125"): (20, 70, 82, 58),
    ("2", "15"): (150, 188, 159, 126),
    ("2", "70"): (136, 122, 106, 115),
    ("2", "125"): (25, 70, 58, 45),
    ("3", "15"): (138, 110, 168, 160),
    ("3", "70"): (174, 120, 150, 139),
    ("3", "125"): (96, 104, 82, 60),
}
PENICILLIN = {
    "1": (89, 88, 97, 94),
    "2": (84, 77, 92, 79),
    "3": (81, 87, 87, 85),
    "4": (87, 92, 89, 84),
    "5": (79, 81, 80, 88),
}
TARGET_DETECTION = {
    ("1", "1"): (90, 102, 114),
    ("1", "2"): (86, 87, 93),
    ("2", "1"): (96, 106, 112),
    ("2", "2"): (84, 90, 91),
    ("3", "1"): (100, 105, 108),
    ("3", "2"): (92, 97, 95),
    ("4", "1"): (92, 96, 98),
    ("4", "2"): (81, 80, 83),
}
UNBALANCED = [
    ("1", "lo", "x", 10.1), ("1", "lo", "y", 12.9), ("1", "hi", "x", 14.2),
    ("1", "hi", "y", 21.0), ("1", "mid", "x", 11.7), ("1", "mid", "y", 15.4),
    ("2", "lo", "x", 9.0), ("2", "lo", "x", 9.8), ("2", "lo", "y", 11.6),
    ("2", "hi", "x", 13.1), ("2", "hi", "y", 19.2), ("2", "hi", "y", 20.5),
    ("2", "mid", "y", 14.0), ("3", "lo", "y", 13.3), ("3", "hi", "x", 15.0),
    ("3", "mid", "x", 12.2), ("3", "mid", "x", 11.1), ("3", "mid", "y", 16.3),
    ("3", "lo", "x", 10.9), ("3", "hi", "y", 22.4),
]  # fmt: skip


def _fit(units, factors) -> StudyEffects:
    result = fit_study_effects(units, factors, Scale.RAW, test_level=0.05, power=0.80)
    assert isinstance(result, StudyEffects), result
    return result


def _terms(result):
    return {term.factors: term for term in result.terms}


@pytest.mark.reference
def test_the_battery_life_experiment_reproduces_its_printed_table():
    units = [
        StudyUnit(f"{material}-{temperature}-{index}", None, {"material": material, "temperature": temperature}, [life], True)
        for (material, temperature), lives in BATTERY.items()
        for index, life in enumerate(lives)
    ]  # fmt: skip

    result = _fit(units, ("material", "temperature"))

    terms = _terms(result)
    printed = {
        ("material",): (10683.72, 2, 7.91, 0.0020),
        ("temperature",): (39118.72, 2, 28.97, None),
        ("material", "temperature"): (9613.78, 4, 3.56, 0.0186),
    }
    assert set(terms) == set(printed)
    for factors, (sum_of_squares, df, f_statistic, p_value) in printed.items():
        term = terms[factors]
        assert round(term.sum_of_squares, 2) == sum_of_squares
        assert (term.numerator_df, term.denominator_df) == (df, 27)
        assert round(term.f_statistic, 2) == f_statistic
        assert term.resolved
        if p_value is None:
            assert term.p_value < 0.0001
        else:
            assert round(term.p_value, 4) == p_value
    assert round(result.residual_sum_of_squares, 2) == 18230.75
    assert round(result.residual_sd**2, 2) == 675.21
    cells = {cell.levels: cell for cell in result.cells}
    assert cells[("1", "15")].estimate == pytest.approx(134.75)
    assert cells[("3", "125")].estimate == pytest.approx(85.5)
    assert [cell.units for cell in result.cells] == [4] * 9


@pytest.mark.reference
def test_the_penicillin_experiment_reproduces_its_printed_table():
    units = [
        StudyUnit(f"{blend}-{treatment}", blend, {"treatment": treatment}, [value], True)
        for blend, values in PENICILLIN.items()
        for treatment, value in zip("ABCD", values, strict=True)
    ]

    result = _fit(units, ("treatment",))

    terms = _terms(result)
    assert set(terms) == {(), ("treatment",)}
    assert terms[()].sum_of_squares == pytest.approx(264)
    assert terms[("treatment",)].sum_of_squares == pytest.approx(70)
    assert result.residual_sum_of_squares == pytest.approx(226)
    assert (terms[()].numerator_df, terms[("treatment",)].numerator_df, result.residual_df) == (
        4,
        3,
        12,
    )
    assert round(terms[("treatment",)].f_statistic, 2) == 1.24
    assert round(terms[()].f_statistic, 2) == 3.50
    assert not terms[("treatment",)].resolved
    means = {mean.level: mean.estimate for mean in result.margins if mean.factor == "treatment"}
    assert means == pytest.approx({"A": 84, "B": 85, "C": 89, "D": 86})
    assert not any(effect.resolved for effect in result.effects if effect.factor == "treatment")


@pytest.mark.reference
def test_the_target_detection_experiment_reproduces_its_printed_table():
    units = [
        StudyUnit(
            f"{operator}-{filter_type}-{clutter}",
            operator,
            {"clutter": clutter, "filter": filter_type},
            [value],
            True,
        )
        for (operator, filter_type), values in TARGET_DETECTION.items()
        for clutter, value in zip(("low", "medium", "high"), values, strict=True)
    ]

    result = _fit(units, ("clutter", "filter"))

    terms = _terms(result)
    assert set(terms) == {(), ("clutter",), ("filter",), ("clutter", "filter")}
    assert round(terms[()].sum_of_squares, 2) == 402.17
    assert round(terms[("clutter",)].sum_of_squares, 2) == 335.58
    assert round(terms[("filter",)].sum_of_squares, 2) == 1066.67
    assert round(terms[("clutter", "filter")].sum_of_squares, 2) == 77.08
    assert round(result.residual_sum_of_squares, 2) == 166.33
    assert [
        terms[key].numerator_df for key in ((), ("clutter",), ("filter",), ("clutter", "filter"))
    ] == [3, 2, 1, 2]
    assert result.residual_df == 15
    assert round(terms[("clutter",)].f_statistic, 2) == 15.13
    assert round(terms[("filter",)].f_statistic, 2) == 96.19
    assert round(terms[("clutter", "filter")].f_statistic, 2) == 3.48
    assert round(terms[("clutter",)].p_value, 4) == 0.0003
    assert terms[("filter",)].p_value < 0.0001
    assert terms[("clutter",)].resolved and terms[("filter",)].resolved
    assert not terms[("clutter", "filter")].resolved


def _sum_to_zero(labels, levels):
    return np.array([
        [(label == level) - (label == levels[-1]) for level in levels[:-1]] for label in labels
    ], dtype=float)  # fmt: skip


def _residual_sum_of_squares(columns, y):
    x = np.hstack([np.ones((len(y), 1)), *columns])
    beta, *_ = np.linalg.lstsq(x, y, rcond=None)
    residual = y - x @ beta
    return float(residual @ residual), beta


def test_an_unbalanced_blocked_design_matches_an_independent_fit():
    blocks, a_levels, b_levels = ("1", "2", "3"), ("hi", "lo", "mid"), ("x", "y")
    units = [
        StudyUnit(f"u{index:02d}", block, {"A": a, "B": b}, [value], True)
        for index, (block, a, b, value) in enumerate(UNBALANCED)
    ]
    y = np.array([row[3] for row in UNBALANCED])
    block = _sum_to_zero([row[0] for row in UNBALANCED], blocks)
    a = _sum_to_zero([row[1] for row in UNBALANCED], a_levels)
    b = _sum_to_zero([row[2] for row in UNBALANCED], b_levels)
    ab = np.hstack([a[:, [i]] * b for i in range(a.shape[1])])
    full, beta = _residual_sum_of_squares([block, a, b, ab], y)
    additive, _ = _residual_sum_of_squares([block, a, b], y)
    expected = {
        (): _residual_sum_of_squares([a, b, ab], y)[0] - full,
        ("A",): _residual_sum_of_squares([block, b], y)[0] - additive,
        ("B",): _residual_sum_of_squares([block, a], y)[0] - additive,
        ("A", "B"): additive - full,
    }

    result = _fit(units, ("A", "B"))

    assert result.residual_sum_of_squares == pytest.approx(full)
    assert result.residual_df == len(y) - 8
    assert {term.factors: term.sum_of_squares for term in result.terms} == pytest.approx(expected)

    def coded(label, levels):
        return [(label == level) - (label == levels[-1]) for level in levels[:-1]]

    def predicted(block_label, a_label, b_label):
        a_row, b_row = coded(a_label, a_levels), coded(b_label, b_levels)
        row = [
            1,
            *coded(block_label, blocks),
            *a_row,
            *b_row,
            *(x * z for x in a_row for z in b_row),
        ]
        return float(np.array(row, dtype=float) @ beta)

    for cell in result.cells:
        over_blocks = [predicted(label, *cell.levels) for label in blocks]
        assert cell.estimate == pytest.approx(sum(over_blocks) / 3)
    for mean in result.margins:
        grid = [
            predicted(*point)
            for point in product(blocks, a_levels, b_levels)
            if mean.level == point[(None, "A", "B").index(mean.factor)]
        ]
        assert mean.estimate == pytest.approx(sum(grid) / len(grid))


def _outlier_design(last_response):
    return [
        StudyUnit(f"{level}-{index}", None, {"A": level}, [value], True)
        for level, values in (
            ("1", (9, 10, 11)),
            ("2", (12, 13, 14)),
            ("3", (18, 19, 20)),
            ("4", (24, 25, last_response)),
        )
        for index, value in enumerate(values)
    ]


def test_a_planted_outlier_matches_the_reference_and_stays_in_the_fit():
    result = _fit(_outlier_design(40), ("A",))
    test = result.outlier_test

    assert isinstance(test, OutlierTest)
    assert test.unit_id == "4-2"
    assert test.studentized_residual == pytest.approx(13.133437458913004, rel=1e-9)
    assert test.df == 7
    assert test.p_value == pytest.approx(3.4622241802193046e-06, rel=1e-9)
    assert test.adjusted_p_value == pytest.approx(4.154669016263165e-05, rel=1e-9)
    assert test.flagged
    assert next(cell.estimate for cell in result.cells if cell.levels == ("4",)) == pytest.approx(
        89 / 3
    )


def test_the_same_design_without_the_planted_outlier_has_no_flag():
    test = _fit(_outlier_design(26), ("A",)).outlier_test

    assert isinstance(test, OutlierTest)
    assert test.adjusted_p_value == 1.0
    assert not test.flagged


def test_one_residual_degree_of_freedom_makes_the_outlier_test_unavailable():
    units = [
        StudyUnit("1-0", None, {"A": "1"}, [8.0], True),
        StudyUnit("1-1", None, {"A": "1"}, [12.0], True),
        StudyUnit("2-0", None, {"A": "2"}, [14.0], True),
    ]
    result = _fit(units, ("A",))

    assert result.outlier_test == "insufficient_residual_df"
    assert result.units[0].standardised_residual == pytest.approx(-1.0)


def test_a_unit_with_leverage_one_has_no_standardised_residual_and_is_not_counted():
    values = {
        ("a1", "b1"): (4.0, 5.0),
        ("a1", "b2"): (7.0, 9.0),
        ("a2", "b1"): (6.0, 6.5),
        ("a2", "b2"): (12.0,),
    }
    units = [
        StudyUnit(f"{a}{b}-{i}", None, {"A": a, "B": b}, [value], True)
        for (a, b), group in values.items()
        for i, value in enumerate(group)
    ]
    result = _fit(units, ("A", "B"))

    alone = next(unit for unit in result.units if unit.unit_id == "a2b2-0")
    assert alone.standardised_residual is None
    test = result.outlier_test
    assert isinstance(test, OutlierTest)
    assert test.adjusted_p_value == pytest.approx(0.762770634336181, rel=1e-9)
