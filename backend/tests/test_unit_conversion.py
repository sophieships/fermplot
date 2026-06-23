"""Tests for unit conversion helpers."""

from uuid import uuid4

import pytest

from app.models.domain import Unit
from app.services.unit_conversion import (
    _lineage_to_root,
    denormalize_value,
    normalize_value,
)


def _make_unit(
    symbol: str,
    *,
    conversion_factor: float | None = None,
    conversion_offset: float | None = None,
    base_unit: Unit | None = None,
) -> Unit:
    unit = Unit(
        id=uuid4(),
        symbol=symbol,
        name=symbol,
        unit_type="test",
        conversion_factor=conversion_factor,
        conversion_offset=conversion_offset,
        base_unit_id=base_unit.id if base_unit is not None else None,
    )
    unit.base_unit = base_unit
    return unit


def test_normalize_value_factor_only_conversion():
    liters = _make_unit("L")
    milliliters = _make_unit("mL", conversion_factor=0.001, base_unit=liters)

    assert normalize_value(500.0, milliliters, liters) == pytest.approx(0.5)


def test_normalize_value_factor_and_offset_conversion():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=5 / 9,
        conversion_offset=-17.777778,
        base_unit=celsius,
    )

    assert normalize_value(212.0, fahrenheit, celsius) == pytest.approx(100.0, abs=1e-5)


def test_denormalize_value_inverts_normalization():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=5 / 9,
        conversion_offset=-17.777778,
        base_unit=celsius,
    )

    # 100°C normalized → should produce 212°F in the original unit
    assert denormalize_value(100.0, celsius, fahrenheit) == pytest.approx(212.0, abs=1e-5)


def test_conversion_edge_cases():
    celsius = _make_unit("°C")
    fahrenheit = _make_unit(
        "°F",
        conversion_factor=5 / 9,
        conversion_offset=-17.777778,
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


def test_lineage_to_root_detects_direct_self_reference_cycle():
    looped = _make_unit("loop")
    # Unit whose base_unit points back at itself must be rejected, not looped.
    looped.base_unit = looped

    with pytest.raises(ValueError, match="cycle detected"):
        _lineage_to_root(looped)


def test_lineage_to_root_detects_multi_unit_cycle():
    a = _make_unit("A", conversion_factor=2.0)
    b = _make_unit("B", conversion_factor=2.0, base_unit=a)
    # Close the chain A -> B -> A so traversal would otherwise loop forever.
    a.base_unit = b

    with pytest.raises(ValueError, match="cycle detected"):
        _lineage_to_root(a)


def test_lineage_to_root_raises_on_orphaned_base_unit_id():
    orphan = _make_unit("orphan")
    # FK is set but the related row is gone (deleted unit): base_unit is None.
    orphan.base_unit_id = uuid4()
    orphan.base_unit = None

    with pytest.raises(ValueError, match="missing its base_unit reference"):
        _lineage_to_root(orphan)


def test_normalize_value_raises_on_cycle_in_conversion():
    celsius = _make_unit("°C")
    loop_a = _make_unit("loopA", conversion_factor=1.0)
    loop_b = _make_unit("loopB", conversion_factor=1.0, base_unit=loop_a)
    loop_a.base_unit = loop_b

    with pytest.raises(ValueError, match="cycle detected"):
        normalize_value(5.0, loop_a, celsius)


def test_normalize_value_converts_three_step_chain_to_root():
    base = _make_unit("base")
    mid = _make_unit("mid", conversion_factor=10.0, base_unit=base)
    leaf = _make_unit("leaf", conversion_factor=2.0, base_unit=mid)

    # leaf -> mid (x2) -> base (x10): 3 units, 2 multiplicative steps to root.
    assert normalize_value(3.0, leaf, base) == pytest.approx(60.0)


def test_normalize_and_denormalize_round_trip_three_step_chain():
    base = _make_unit("base")
    mid = _make_unit("mid", conversion_factor=10.0, base_unit=base)
    leaf = _make_unit("leaf", conversion_factor=2.0, base_unit=mid)

    normalized = normalize_value(3.0, leaf, base)
    assert denormalize_value(normalized, base, leaf) == pytest.approx(3.0)


def test_round_trip_three_step_chain_with_offsets_at_two_levels():
    base = _make_unit("base")
    mid = _make_unit("mid", conversion_factor=2.0, conversion_offset=5.0, base_unit=base)
    leaf = _make_unit("leaf", conversion_factor=3.0, conversion_offset=-1.0, base_unit=mid)

    # to_root: ((7*3 - 1) * 2 + 5) = 45; from_root must reverse both offsets.
    root_value = normalize_value(7.0, leaf, base)
    assert root_value == pytest.approx(45.0)
    assert denormalize_value(root_value, base, leaf) == pytest.approx(7.0)


def test_convert_between_two_branches_sharing_a_root():
    base = _make_unit("base")
    centi = _make_unit("centi", conversion_factor=0.01, base_unit=base)
    milli = _make_unit("milli", conversion_factor=0.001, base_unit=base)

    # 100 centi -> 1.0 base -> 1000 milli (sibling branches off one root).
    assert normalize_value(100.0, centi, milli) == pytest.approx(1000.0)
