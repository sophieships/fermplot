"""Level ordering for study effect references."""

from decimal import Decimal, InvalidOperation
from typing import Literal

type FactorCoding = Literal["number", "categories"]


def ordered_study_levels(labels: set[str]) -> tuple[str, ...]:
    """Order levels numerically when all are finite decimals, or as text."""
    try:
        numbers = {label: Decimal(label) for label in labels}
    except InvalidOperation:
        return tuple(sorted(labels))
    if not all(number.is_finite() for number in numbers.values()):
        return tuple(sorted(labels))
    return tuple(sorted(labels, key=lambda label: (numbers[label], label)))
