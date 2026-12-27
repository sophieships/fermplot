"""Helpers for converting values through the existing Unit hierarchy.

Arithmetic is exact: the source value is taken as the rational its binary64 exactly
is, each step of the base-unit chain applies its ratio factor and offset in rational
arithmetic, and the result is rounded to binary64 once at the end
(docs/contracts/metric-identity.md, "Exact conversion ratios").
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from typing import Optional
from uuid import UUID

from app.core.parse_refusal_codes import NON_FINITE_VALUE
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import Unit


def _unit_key(unit: Unit) -> UUID | str | int:
    unit_id = getattr(unit, "id", None)
    if unit_id is not None:
        return unit_id
    symbol = getattr(unit, "symbol", None)
    return symbol if symbol is not None else id(unit)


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
    seen: set[UUID | str | int] = set()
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

    Conversion requires a shared root and a usable ratio on each step of both chains
    (docs/contracts/metric-identity.md, "Dimensional compatibility").

    Raises:
        ValueError: either chain is cyclic or missing a loaded ``base_unit``.
    """
    return _unit_key(conversion_root(left)) == _unit_key(conversion_root(right))


def _chain_identity(unit: Unit) -> str:
    steps = [
        f"{step.symbol}[{step.conversion_factor_exact},{step.conversion_offset_exact or '0'}]"
        for step in _lineage_to_root(unit)[:-1]
    ]
    return ">".join([*steps, conversion_root(unit).symbol])


def conversion_rule_identity(from_unit: Unit, to_unit: Unit) -> str:
    """Name the ratios a conversion applies, so a later rule correction can find its rows.

    The text carries every factor and offset on both chains, so two units whose ratios
    were edited produce different identities for the same pair of symbols.
    """
    return f"{_chain_identity(from_unit)}|{_chain_identity(to_unit)}"


def conversion_coefficients(from_unit: Unit, to_unit: Unit) -> tuple[Fraction, Fraction]:
    """Return the exact factor and offset of a conversion between compatible units."""
    if not units_share_dimension(from_unit, to_unit):
        raise ValueError(f"Unit '{from_unit.symbol}' is not convertible to '{to_unit.symbol}'")
    offset = _from_root(_to_root(Fraction(0), from_unit), to_unit)
    return _from_root(_to_root(Fraction(1), from_unit), to_unit) - offset, offset


@dataclass(frozen=True)
class ColumnConversion:
    """Reuse one unit pair within a normalization pass over a fixed catalog."""

    source: Unit
    target: Unit

    @cached_property
    def compatible(self) -> bool:
        return units_share_dimension(self.source, self.target)

    @cached_property
    def rule(self) -> str:
        return conversion_rule_identity(self.source, self.target)

    @cached_property
    def _coefficients(self) -> tuple[Fraction, Fraction]:
        return conversion_coefficients(self.source, self.target)

    def convert(self, value: float | None) -> float | None:
        """Round once, checking the ratios only when a finite reading needs them."""
        numeric = _as_float(value)
        if numeric is None:
            return None
        factor, offset = self._coefficients
        return _rounded(Fraction(numeric) * factor + offset, numeric, self.source, self.target)


def _rounded(converted: Fraction, value: float, from_unit: Unit, to_unit: Unit) -> float:
    try:
        return float(converted)
    except OverflowError as exc:
        raise ConversionOverflowError(value, from_unit, to_unit) from exc


def _convert_value(
    value: float, from_unit: Unit, to_unit: Unit, root_factor: Fraction | None
) -> float:
    if root_factor is None and not units_share_dimension(from_unit, to_unit):
        raise ValueError(f"Unit '{from_unit.symbol}' is not convertible to '{to_unit.symbol}'")

    root_value = _to_root(Fraction(value), from_unit)
    if root_factor is not None:
        root_value *= root_factor
    return _rounded(_from_root(root_value, to_unit), value, from_unit, to_unit)


def normalize_value(
    value: float | int | None,
    from_unit: Unit | None,
    to_unit: Unit | None,
    *,
    root_factor: Fraction | None = None,
) -> float | None:
    """Convert a value from the source unit into the target normalized unit.

    A supplied factor converts between roots before rounding to the target unit.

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
    return _convert_value(numeric_value, from_unit, to_unit, root_factor)
