"""One decimal setting has one coordinate in the fit, its predictions and the planner."""

import math
from decimal import Decimal, localcontext
from uuid import UUID

import pytest

from app.core.numeric_coding import coded_coordinate
from app.schemas.design_planner import PlannerFactor
from app.schemas.study_effects import EffectsNumericCoding
from app.services.design_planner import settings
from app.services.effects.fit.design import EffectsDesign, coded_value, natural_value

pytestmark = pytest.mark.reference

AXIAL, HALF = "21940495165.17771400068637459", "13332820558.530946151077990927"


@pytest.mark.parametrize("precision", [9, 28, 80, 420])
def test_a_storable_level_beside_a_rounding_midpoint_has_one_coordinate(precision):
    levels = ("-" + AXIAL, "-" + HALF, "0", HALF, AXIAL)
    axis = PlannerFactor(factor_id=UUID(int=1), low="-" + HALF, high=HALF)
    with localcontext(prec=precision):
        design = EffectsDesign(
            [(None, (level,)) for level in levels],
            ("A",),
            ("A",),
            factorial_levels={"A": ("-" + HALF, HALF)},
        )
        coding = design.coding["A"]
        assert isinstance(coding, EffectsNumericCoding)
        codes = {
            design.codes[0][AXIAL],
            coded_value(coding, Decimal(AXIAL)),
            settings.coded_value(axis, Decimal(AXIAL)),
        }
    assert codes == {1.645600424070748}


def test_planner_rounds_a_stored_halfway_value_to_even():
    limit = "316912650057.057350374175801344"
    axis = PlannerFactor(factor_id=UUID(int=1), low="-" + limit, high=limit)
    with localcontext(prec=80):
        code = settings.coded_value(axis, Decimal("0.009007199254740993"))
    # The exact ratio (2**53 + 1) / 2**98 is halfway between two binary64 values.
    assert code == 2.0**-45


def test_a_long_decimal_rounds_once():
    value = Decimal("1.00000000000000002775557561562791351059")
    assert coded_coordinate(value, Decimal(0), Decimal(3)) == 1 / 3


@pytest.mark.parametrize(
    "value,expected",
    [("1E+999999999", math.inf), ("-1E+400", -math.inf), ("1E-999999999", 0.0)],
)
def test_extreme_exponents_are_bounded(value, expected):
    assert coded_coordinate(Decimal(value), Decimal(0), Decimal(3)) == expected


@pytest.mark.parametrize("precision", [9, 28])
@pytest.mark.parametrize(
    ("center", "half_range"),
    [
        ("0", "1"),
        ("37", "3"),
        ("7.025", "0.025"),
        ("1", "1E-18"),
        ("1E+20", "1E-18"),
        ("0", "1E+18"),
    ],
)
@pytest.mark.parametrize(
    "coded", [0.0, 1.0, -5 / 3, 1 / 3, 0.1 + 2**-56, 0.25e-18, -1e-40, 2.0**-60]
)
def test_a_planned_value_codes_back_to_the_same_coordinate(precision, center, half_range, coded):
    coding = EffectsNumericCoding(
        kind="numeric", center=Decimal(center), half_range=Decimal(half_range), unit=None
    )
    with localcontext(prec=precision):
        assert coded_value(coding, natural_value(coding, coded)) == coded


def test_a_fitted_level_keeps_its_own_decimal():
    levels = ("34", "36.3", "37.5", "43")
    design = EffectsDesign([(None, (level,)) for level in levels], ("A",), ("A",))
    coding = design.coding["A"]
    assert isinstance(coding, EffectsNumericCoding)
    assert [str(natural_value(coding, design.codes[0][level])) for level in levels] == [*levels]
