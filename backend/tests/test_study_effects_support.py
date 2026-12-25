"""Support labels whose binary64 leverages fall on the wrong side of the limit."""

import pytest

from app.core.response_objective import ResponseObjective
from app.services.effects.fit.design import StudyUnit
from app.services.effects.fit.equipment import check_equipment_setting
from app.services.effects.fit.model import fit_effects_design
from app.services.effects.fit.optimum import search_optima
from app.services.effects.fit.predictions import fitted_grid
from app.services.effects.fit.result import Scale, StudyEffects
from app.services.effects.fit.selection import StudyEffectsDesign


def _predictor(points, *, numeric, model="main_effects", blocks=None):
    names = "ABC"[: len(points[0])]
    units = [
        StudyUnit(
            str(i),
            blocks[i] if blocks else None,
            dict(zip(names, levels, strict=True)),
            [float(i * 7 % 5)],
            True,
        )
        for i, levels in enumerate(points)
    ]
    # Name the numeric factors, or a factor with three levels can be coded as categorical.
    design = StudyEffectsDesign(units, names, model, numeric_factors=numeric)
    result = fit_effects_design(
        design,
        [unit.responses for unit in design.units],
        Scale.RAW,
        max_cells=None,
        test_level=0.05,
        power=0.8,
        declared_numeric=numeric,
    )
    assert isinstance(result, StudyEffects) and result.predictor is not None
    return result.predictor


def _statuses(predictor, points, blocks=None):
    names = predictor.design.factors
    return [
        predictor.predict(
            dict(zip(names, levels, strict=True)), block=blocks[i] if blocks else None
        )["support"]["status"]
        for i, levels in enumerate(points)
    ]


CURVE = [("0",), ("1",), ("1",), ("10000000",)]


def test_a_fitted_run_is_never_hidden_extrapolation():
    points = [
        ("2", "19999998"),
        ("5", "50000003"),
        ("7", "70000001"),
        ("0", "4"),
        ("0", "0"),
        ("5", "50000000"),
    ]
    assert _statuses(_predictor(points, numeric="AB"), points) == ["tested"] * 6


def test_a_fitted_run_in_its_block_is_never_hidden_extrapolation():
    points = [
        ("0", "9"),
        ("0", "3"),
        ("6", "6000001"),
        ("9", "9000000"),
        ("2", "2000007"),
        ("6", "6000004"),
    ]
    predictor = _predictor(points, numeric="AB", blocks="XYYYXX")
    assert _statuses(predictor, points, "XYYYXX") == ["tested"] * 6


def test_a_fitted_run_in_its_category_is_never_hidden_extrapolation():
    points = [
        ("8", "8000001", "X"),
        ("0", "3", "Y"),
        ("1", "1000000", "Y"),
        ("2", "2000001", "Y"),
        ("8", "8000000", "Y"),
        ("1", "1000001", "X"),
    ]
    assert _statuses(_predictor(points, numeric="AB"), points) == ["tested"] * 6


def test_every_reader_of_support_accepts_a_fitted_run():
    predictor = _predictor(CURVE, numeric="A", model="full_quadratic")
    # The run at A = 0 has response 0, the least of the four.
    grid = fitted_grid(predictor)
    assert grid is not None and grid.estimates[0] == pytest.approx(0, abs=1e-6)
    check = check_equipment_setting(predictor, [], {"A": "0"}, half_widths={"A": "0"})
    assert check["center"]["status"] == "pass"
    optimum = search_optima(
        predictor.design,
        predictor.fit,
        predictor.settings,
        model="full_quadratic",
        objective=ResponseObjective.MINIMIZE,
    )[()]
    assert optimum["natural"] == {"A": 0}
    assert optimum["label"] == "Run design point"


@pytest.mark.parametrize(
    ("points", "a", "b"),
    [
        # Rational arithmetic puts h / h_max past 1 + 10⁻⁹ by 1.9e-10 here and 5.7e-9 below.
        (
            [
                ("1", "1048576"),
                ("2", "2097150"),
                ("0", "2"),
                ("4", "4194304"),
                ("0", "0"),
                ("-4", "-4194304"),
            ],
            "-2.5",
            "-2621441.289692420592648498",
        ),
        (
            [
                ("4", "33554432"),
                ("-4", "-33554432"),
                ("3", "25165826"),
                ("0", "-1"),
                ("1", "8388606"),
                ("-3", "-25165824"),
                ("-3", "-25165822"),
                ("-2", "-16777216"),
            ],
            "3",
            "25165822.080645148524673611",
        ),
    ],
)
def test_a_setting_just_past_the_limit_is_hidden_extrapolation(points, a, b):
    predictor = _predictor(points, numeric="AB")
    check = check_equipment_setting(
        predictor, [], {"A": a, "B": b}, half_widths={"A": "0", "B": "0"}
    )
    assert check["center"]["status"] == "violation"
    assert check["center"]["reason"] == "hidden_extrapolation"


def test_support_uses_the_row_of_the_selected_block():
    points = [("0",), ("1",), ("0",), ("0",)]
    predictor = _predictor(points, numeric="A", blocks="XXYY")
    # A = 1 was run in block X only, where h = 1. The block average has h = 11/8.
    assert _statuses(predictor, [("1",)], "X") == ["tested"]
    assert _statuses(predictor, [("1",)]) == ["hidden_extrapolation"]


def test_tolerance_box_entirely_beyond_the_leverage_limit():
    rows = [
        (-4, -4194304),
        (-1, -1048577),
        (3, 3145728),
        (-3, -3145726),
        (-3, -3145726),
        (0, 1),
        (4, 4194304),
        (3, 3145729),
    ]
    predictor = _predictor([(str(a), str(b)) for a, b in rows * 16], numeric="AB")
    result = check_equipment_setting(
        predictor,
        [],
        {"A": "0.5", "B": "524290.287955870810267322"},
        half_widths={"A": "0", "B": "0.000000001"},
    )
    assert result["tolerance"]["status"] == "violation"
    assert result["center"]["reason"] == "hidden_extrapolation"
