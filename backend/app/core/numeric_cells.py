"""The one reading of a numeric source cell that every ingestion parser applies."""

from __future__ import annotations

import math
import re
from enum import StrEnum

PLAIN_DECIMAL = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$", re.ASCII)
# A superset of pandas' default NA strings, case-folded, so a time cell pandas reads as
# NaN is always a missing cell here and never reaches the timestamp parser.
MISSING_MARKERS = frozenset(
    {
        "",
        "na",
        "n/a",
        "nan",
        "-nan",
        "null",
        "none",
        "<na>",
        "#na",
        "#n/a",
        "#n/a n/a",
        "1.#ind",
        "-1.#ind",
        "1.#qnan",
        "-1.#qnan",
    }
)
NON_FINITE_MARKERS = frozenset({"inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"})


class CellReading(StrEnum):
    """What a numeric source cell holds: a finite number or the reason it does not."""

    FINITE = "finite"
    MISSING = "missing"
    NON_FINITE = "non_finite"
    NOT_NUMERIC = "not_numeric"


def plain_decimal(token: str) -> float | None:
    """Return the float of an ASCII decimal token with optional sign and exponent, else None."""
    if PLAIN_DECIMAL.fullmatch(token) is None:
        return None
    return float(token)


def read_cell(text: str) -> tuple[CellReading, float | None]:
    """Read one CSV cell, ignoring surrounding whitespace and the case of marker words."""
    token = text.strip()
    folded = token.casefold()
    if folded in MISSING_MARKERS:
        return CellReading.MISSING, None
    if folded in NON_FINITE_MARKERS:
        return CellReading.NON_FINITE, None
    number = plain_decimal(token)
    if number is None:
        return CellReading.NOT_NUMERIC, None
    if not math.isfinite(number):
        return CellReading.NON_FINITE, None
    return CellReading.FINITE, number
