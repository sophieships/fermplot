"""Exact integer ratios for unit conversion factors and offsets.

A ratio lives in the database as a ``(numerator, denominator)`` pair of ``bigint``
columns in lowest terms with a positive denominator; in Python it is a
:class:`fractions.Fraction`. This module owns the two directions of that mapping and
the interpretation of user-supplied text and JSON numbers, so the units API, the
conversion service, and the migration backfill agree on what a ratio means.
"""

from __future__ import annotations

from fractions import Fraction

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1


def ratio_from_columns(numerator: int | None, denominator: int | None) -> Fraction | None:
    """Rebuild a ratio from its two columns; both ``None`` means no ratio."""
    if numerator is None and denominator is None:
        return None
    if numerator is None or denominator is None:
        raise ValueError("ratio numerator and denominator must be set together")
    return Fraction(int(numerator), int(denominator))


def ratio_to_columns(ratio: Fraction | None) -> tuple[int | None, int | None]:
    """Reduce a ratio to the ``bigint`` pair the database stores.

    Raises:
        ValueError: If the reduced numerator or denominator does not fit in ``bigint``.
    """
    if ratio is None:
        return None, None
    reduced = Fraction(ratio)
    for part in (reduced.numerator, reduced.denominator):
        if not INT64_MIN <= part <= INT64_MAX:
            raise ValueError(f"ratio {reduced} does not fit in bigint")
    return reduced.numerator, reduced.denominator


def parse_ratio(value: str | int | float | Fraction) -> Fraction:
    """Interpret API input as an exact ratio.

    A string is a ratio (``"5/9"``) or decimal text (``"0.001"``, ``"1e-3"``). A JSON
    number arrives as a float and is read as the shortest decimal that round-trips to
    it, so ``0.1`` means 1/10 rather than the binary64 expansion of 0.1.

    Raises:
        ValueError: If the text is not a finite ratio or number.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise ValueError("a ratio cannot be a boolean")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("a ratio must be finite")
        return Fraction(repr(value))
    text = value.strip()
    if not text:
        raise ValueError("a ratio cannot be empty")
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"'{value}' is not a ratio or decimal number") from exc
