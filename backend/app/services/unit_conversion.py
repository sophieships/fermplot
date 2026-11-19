"""Helpers for converting values through the existing Unit hierarchy.

Arithmetic is exact: the source value is taken as the rational its binary64 exactly
is, each step of the base-unit chain applies its ratio factor and offset in rational
arithmetic, and the result is rounded to binary64 once at the end
(docs/contracts/metric-identity.md, "Exact conversion ratio amendment (2026-09-03)").
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Optional
from uuid import UUID

from app.core.parse_refusal_codes import NON_FINITE_VALUE
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Unit


def _unit_key(unit: Unit) -> UUID | str:
    unit_id = getattr(unit, "id", None)
    return unit_id if unit_id is not None else getattr(unit, "symbol", id(unit))


class NonFiniteValueError(ValueError):
    """One value cannot be converted because it is NaN or an infinity.

    Separate from the structural errors this module raises: a stored NaN is a valid "no
    reading" marker, so a caller can degrade the one row, while a cyclic chain or a unit
    with no usable factor is a catalog defect that no row can be written around.
    """


class ConversionOverflowError(Refusal, OverflowError):
    """A finite value whose value in the target unit is too large for a binary64 float.

    Attributes:
        from_symbol: The symbol of the unit the value is in.
        to_symbol: The symbol of the unit the conversion targets.
    """

    def __init__(self, value: float, from_unit: Unit, to_unit: Unit) -> None:
        message = f"{value!r} {from_unit.symbol} is too large to convert to {to_unit.symbol}"
        super().__init__(
            RefusalKind.INVALID,
            NON_FINITE_VALUE,
            text=message,
            message=message,
            unit=from_unit.symbol,
            canonical_unit=to_unit.symbol,
        )
        self.from_symbol = from_unit.symbol
        self.to_symbol = to_unit.symbol


def _as_float(value: float | int | None) -> float | None:
    if value is None:
        return None
    numeric_value = float(value)
    if not math.isfinite(numeric_value):
        raise NonFiniteValueError("Only finite values can be converted between units")
    return numeric_value


def _lineage_to_root(unit: Unit) -> list[Unit]:
    lineage: list[Unit] = []
    seen: set[UUID | str] = set()
    current: Optional[Unit] = unit

    while current is not None:
        unit_key = _unit_key(current)
        if unit_key in seen:
            raise ValueError("Unit conversion cycle detected")
        seen.add(unit_key)
        lineage.append(current)
        base_unit = getattr(current, "base_unit", None)
        if getattr(current, "base_unit_id", None) is not None and base_unit is None:
            raise ValueError(f"Unit '{current.symbol}' is missing its base_unit reference")
        current = base_unit

    return lineage


def _assert_step_configured(unit: Unit) -> tuple[Fraction, Fraction]:
    factor = unit.conversion_factor_ratio
    if factor is None or factor == 0:
        raise ValueError(f"Unit '{unit.symbol}' is missing a usable conversion_factor")

    offset = unit.conversion_offset_ratio
    return factor, offset if offset is not None else Fraction(0)


def _to_root(value: Fraction, unit: Unit) -> Fraction:
    """Walk from a derived unit to the root, applying factor+offset at each step."""
    converted = value
    for current in _lineage_to_root(unit)[:-1]:
        factor, offset = _assert_step_configured(current)
        converted = (converted * factor) + offset
    return converted


def _from_root(value: Fraction, unit: Unit) -> Fraction:
    converted = value
    for current in reversed(_lineage_to_root(unit)[:-1]):
        factor, offset = _assert_step_configured(current)
        converted = (converted - offset) / factor
    return converted


def conversion_root(unit: Unit) -> Unit:
    """Return the root of a unit's base-unit chain."""
    return _lineage_to_root(unit)[-1]


def units_share_dimension(left: Unit, right: Unit) -> bool:
    """Whether two units share a base-unit root.

    Sharing a root is the dimensional check every write path applies before converting
    (docs/contracts/metric-identity.md, "Unit resolution amendment (2026-08-30)"). It is
    necessary but not sufficient: a step of either chain can still lack a usable ratio,
    which ``normalize_value`` reports. ``Unit.unit_type`` stays an informational label.

    Raises:
        ValueError: either chain is cyclic or missing a loaded ``base_unit``.
    """
    return _unit_key(conversion_root(left)) == _unit_key(conversion_root(right))


def _chain_identity(unit: Unit) -> str:
    steps = [
        f"{step.symbol}[{step.conversion_factor_exact},"
        f"{step.conversion_offset_exact or '0'}]"
        for step in _lineage_to_root(unit)[:-1]
    ]
    return ">".join([*steps, conversion_root(unit).symbol])


def conversion_rule_identity(from_unit: Unit, to_unit: Unit) -> str:
    """Name the ratios a conversion applies, so a later rule correction can find its rows.

    The text carries every factor and offset on both chains, so two units whose ratios
    were edited produce different identities for the same pair of symbols.
    """
    return f"{_chain_identity(from_unit)}|{_chain_identity(to_unit)}"


def _convert_value(value: float, from_unit: Unit, to_unit: Unit) -> float:
    from_root = _lineage_to_root(from_unit)
    to_root = _lineage_to_root(to_unit)

    if _unit_key(from_root[-1]) != _unit_key(to_root[-1]):
        raise ValueError(f"Unit '{from_unit.symbol}' is not convertible to '{to_unit.symbol}'")

    root_value = _to_root(Fraction(value), from_unit)
    try:
        return float(_from_root(root_value, to_unit))
    except OverflowError as exc:
        raise ConversionOverflowError(value, from_unit, to_unit) from exc


def normalize_value(
    value: float | int | None,
    from_unit: Unit | None,
    to_unit: Unit | None,
) -> float | None:
    """Convert a value from the source unit into the target normalized unit.

    Raises:
        NonFiniteValueError: the value is NaN or an infinity.
        ConversionOverflowError: the converted value is too large for a float.
    """
    numeric_value = _as_float(value)
    if numeric_value is None:
        return None
    if from_unit is None or to_unit is None:
        return numeric_value
    if _unit_key(from_unit) == _unit_key(to_unit):
        return numeric_value
    return _convert_value(numeric_value, from_unit, to_unit)


def denormalize_value(
    value: float | int | None,
    normalized_unit: Unit | None,
    original_unit: Unit | None,
) -> float | None:
    """Convert a normalized value back into the original source unit."""
    numeric_value = _as_float(value)
    if numeric_value is None:
        return None
    if normalized_unit is None or original_unit is None:
        return numeric_value
    if _unit_key(normalized_unit) == _unit_key(original_unit):
        return numeric_value
    return _convert_value(numeric_value, normalized_unit, original_unit)
