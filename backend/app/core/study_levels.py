"""Level ordering for study effect references."""

from decimal import Decimal, InvalidOperation
from typing import Literal

type FactorStratum = Literal["whole_plot", "sub_plot"]
type FactorCoding = Literal["number", "categories"]


def study_level_label(numeric: Decimal | str) -> str:
    """Use fixed decimal notation without redundant fractional zeros."""
    whole, _, fraction = format(Decimal(numeric), "f").partition(".")
    fraction = fraction.rstrip("0")
    return f"{whole}.{fraction}" if fraction else "0" if whole == "-0" else whole


def ordered_study_levels(labels: set[str]) -> tuple[str, ...]:
    """Order levels numerically when all are finite decimals, or as text."""
    try:
        numbers = {label: Decimal(label) for label in labels}
    except InvalidOperation:
        return tuple(sorted(labels))
    if not all(number.is_finite() for number in numbers.values()):
        return tuple(sorted(labels))
    return tuple(sorted(labels, key=lambda label: (numbers[label], label)))
