"""Tests for unit conversion helpers."""

import math
import struct
from fractions import Fraction
from sys import float_info
from uuid import uuid4

import pytest

from app.models.domain import Unit
from app.services.unit_conversion import (
    ColumnConversion,
    ConversionOverflowError,
    NonFiniteValueError,
    _lineage_to_root,
    conversion_coefficients,
    conversion_root,
    normalize_value,
)


def _make_unit(
    symbol: str,
    *,
    conversion_factor: Fraction | None = None,
    conversion_offset: Fraction | None = None,
    base_unit: Unit | None = None,
) -> Unit:
    unit = Unit(
        id=uuid4(),
        symbol=symbol,
        name=symbol,
        unit_type="test",
        base_unit_id=base_unit.id if base_unit is not None else None,
    )
    unit.set_conversion_factor(conversion_factor)
    unit.set_conversion_offset(conversion_offset)
    unit.base_unit = base_unit
    return unit


def test_normalize_value_factor_only_conversion():
    liters = _make_unit("L")
    milliliters = _make_unit("mL", conversion_factor=Fraction(1, 1000), base_unit=liters)

    assert normalize_value(500.0, milliliters, liters) == 0.5


@pytest.mark.parametrize("missing", ["source", "target"])
def test_normalize_value_passes_a_value_through_when_one_unit_is_missing(missing):
    liters = _make_unit("L")
    milliliters = _make_unit("mL", conversion_factor=Fraction(1, 1000), base_unit=liters)
    source, target = (None, liters) if missing == "source" else (milliliters, None)

    assert normalize_value(500.0, source, target) == 500.0


def test_normalize_value_converts_a_root_value_to_a_derived_unit():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit=celsius,
    )

    assert normalize_value(100.0, celsius, fahrenheit) == 212.0


def test_conversion_edge_cases():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit=celsius,
    )
    psi = _make_unit("psi")
    broken = _make_unit("broken", base_unit=celsius)

    assert normalize_value(None, fahrenheit, celsius) is None
    assert normalize_value(12.5, celsius, celsius) == 12.5

    with pytest.raises(ValueError, match="missing a usable conversion_factor"):
        normalize_value(12.5, broken, celsius)

    with pytest.raises(ValueError, match="not convertible"):
        normalize_value(12.5, psi, celsius)


def test_a_non_finite_value_is_separable_from_a_catalog_defect():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit=celsius,
    )
    broken = _make_unit("broken", base_unit=celsius)

    with pytest.raises(NonFiniteValueError):
        normalize_value(float("nan"), fahrenheit, celsius)

    structural = pytest.raises(ValueError, match="missing a usable conversion_factor")
    with structural as raised:
        normalize_value(12.5, broken, celsius)
    assert not isinstance(raised.value, NonFiniteValueError)


def test_a_result_too_large_for_a_float_names_the_value_and_both_units():
    liters = _make_unit("L")
    milliliters = _make_unit("mL", conversion_factor=Fraction(1, 1000), base_unit=liters)

    with pytest.raises(
        ConversionOverflowError, match=r"^-1e\+308 L is too large to convert to mL$"
    ):
        normalize_value(-1e308, liters, milliliters)


def test_conversion_root_distinguishes_transient_units_without_symbols() -> None:
    root = Unit()
    child = Unit(base_unit=root)

    assert conversion_root(child) is root


def test_lineage_to_root_detects_direct_self_reference_cycle():
    looped = _make_unit("loop")
    looped.base_unit = looped

    with pytest.raises(ValueError, match="cycle detected"):
        _lineage_to_root(looped)


def test_lineage_to_root_raises_on_orphaned_base_unit_id():
    orphan = _make_unit("orphan")
    orphan.base_unit_id = uuid4()
    orphan.base_unit = None

    with pytest.raises(ValueError, match="missing its base_unit reference"):
        _lineage_to_root(orphan)


def test_normalize_value_raises_on_cycle_in_conversion():
    celsius = _make_unit("°C")
    loop_a = _make_unit("loopA", conversion_factor=Fraction(1))
    loop_b = _make_unit("loopB", conversion_factor=Fraction(1), base_unit=loop_a)
    loop_a.base_unit = loop_b

    with pytest.raises(ValueError, match="cycle detected"):
        normalize_value(5.0, loop_a, celsius)


def test_round_trip_three_step_chain_with_offsets_at_two_levels():
    base = _make_unit("base")
    mid = _make_unit(
        "mid", conversion_factor=Fraction(2), conversion_offset=Fraction(5), base_unit=base
    )
    leaf = _make_unit(
        "leaf", conversion_factor=Fraction(3), conversion_offset=Fraction(-1), base_unit=mid
    )

    root_value = normalize_value(7.0, leaf, base)
    assert root_value == 45.0
    assert normalize_value(root_value, base, leaf) == 7.0


def test_convert_between_two_branches_sharing_a_root():
    base = _make_unit("base")
    centi = _make_unit("centi", conversion_factor=Fraction(1, 100), base_unit=base)
    milli = _make_unit("milli", conversion_factor=Fraction(1, 1000), base_unit=base)

    assert normalize_value(100.0, centi, milli) == 1000.0


def test_offset_conversion_is_exact_at_the_reference_points():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit=celsius,
    )

    assert normalize_value(68.0, fahrenheit, celsius) == 20.0
    assert normalize_value(-40.0, fahrenheit, celsius) == -40.0
    assert normalize_value(98.6, fahrenheit, celsius) == 37.0
    assert normalize_value(37.0, celsius, fahrenheit) == 98.6


def test_chain_rounds_once_not_per_step():
    base = _make_unit("base")
    mid = _make_unit("mid", conversion_factor=Fraction(3), base_unit=base)
    leaf = _make_unit("leaf", conversion_factor=Fraction(3), base_unit=mid)

    # The binary64 0.1 is 3602879701896397 / 2**55; times 9 exactly and rounded once it
    # is the binary64 nearest 0.9, whereas rounding after each step gives 0.1 * 3 * 3.
    assert normalize_value(0.1, leaf, base) == 0.9
    assert 0.1 * 3 * 3 == 0.9000000000000001


def test_conversion_coefficients_preserve_the_exact_scale_and_offset():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit=celsius,
    )
    kelvin = _make_unit(
        "K",
        conversion_factor=Fraction(1),
        conversion_offset=Fraction(-5463, 20),
        base_unit=celsius,
    )

    assert conversion_coefficients(fahrenheit, kelvin) == (Fraction(5, 9), Fraction(45967, 180))


def test_conversion_coefficients_refuse_units_without_a_shared_root():
    with pytest.raises(ValueError, match="'L' is not convertible to 'h'"):
        conversion_coefficients(_make_unit("L"), _make_unit("h"))


def test_column_conversion_rounds_once_across_both_branches():
    root = _make_unit("base")
    mid = _make_unit("mid", conversion_factor=Fraction(3), base_unit=root)
    leaf = _make_unit("leaf", conversion_factor=Fraction(3), base_unit=mid)
    target = _make_unit(
        "target",
        conversion_factor=Fraction(5, 9),
        conversion_offset=Fraction(-160, 9),
        base_unit=root,
    )
    for source, destination in [(leaf, root), (root, leaf), (leaf, target), (target, leaf)]:
        column = ColumnConversion(source, destination)
        for value in (
            -0.0,
            0.1,
            -40.0,
            32.0,
            math.nextafter(32.0, 0),
            math.nextafter(32.0, math.inf),
            math.ulp(0.0),
            -math.ulp(0.0),
            float_info.min,
            float_info.max / 32,
        ):
            actual = column.convert(value)
            expected = normalize_value(value, source, destination)
            assert actual is not None and expected is not None
            assert struct.pack(">d", actual) == struct.pack(">d", expected)


@pytest.mark.parametrize("value", [float_info.max, -float_info.max])
def test_column_overflow_names_the_original_value_and_units(value):
    liters = _make_unit("L")
    milliliters = _make_unit("mL", conversion_factor=Fraction(1, 1000), base_unit=liters)
    column = ColumnConversion(liters, milliliters)
    with pytest.raises(ConversionOverflowError) as error:
        column.convert(value)
    assert str(error.value) == f"{value} L is too large to convert to mL"
    assert column.convert(0.25) == 250.0


def test_column_conversion_checks_readings_before_requiring_a_factor():
    root = _make_unit("root")
    column = ColumnConversion(_make_unit("broken", base_unit=root), root)
    assert column.convert(None) is None
    for value in (math.nan, math.inf, -math.inf):
        with pytest.raises(NonFiniteValueError):
            column.convert(value)
    with pytest.raises(ValueError, match="missing a usable conversion_factor"):
        column.convert(1.0)


def test_conversion_rejects_non_finite_values():
    liters = _make_unit("L")
    milliliters = _make_unit("mL", conversion_factor=Fraction(1, 1000), base_unit=liters)

    with pytest.raises(ValueError, match="finite"):
        normalize_value(float("inf"), milliliters, liters)
    with pytest.raises(ValueError, match="finite"):
        normalize_value(float("nan"), milliliters, liters)
    with pytest.raises(ValueError, match="finite"):
        normalize_value(float("inf"), liters, liters)
    with pytest.raises(ValueError, match="finite"):
        normalize_value(float("nan"), None, liters)
    with pytest.raises(ValueError, match="finite"):
        normalize_value(float("-inf"), liters, milliliters)
