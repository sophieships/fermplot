"""Shared validation primitives for scientific catalog definitions."""

import math
from dataclasses import dataclass
from fractions import Fraction
from uuid import UUID

from app.models.domain import Unit


class CatalogueTooLarge(ValueError):
    """The serialized catalog exceeds its size limit."""


@dataclass(frozen=True)
class CatalogueIssue:
    """One reason an approved pilot catalog cannot be admitted."""

    code: str
    reference: str
    detail: str


class InvalidChain(ValueError):
    """A malformed unit chain with a stable readiness diagnostic."""

    def __init__(self, code: str, unit_id: UUID, detail: str) -> None:
        self.issue = CatalogueIssue(code, str(unit_id), detail)


def conversion_ratio(unit: Unit, kind: str) -> Fraction | None:
    """Read a stored ratio only if its integers are already in reduced form."""
    numerator = getattr(unit, f"conversion_{kind}_numerator")
    denominator = getattr(unit, f"conversion_{kind}_denominator")
    if numerator is None and denominator is None:
        return None
    if (
        type(numerator) is not int
        or type(denominator) is not int
        or denominator <= 0
        or math.gcd(numerator, denominator) != 1
    ):
        raise InvalidChain("invalid_ratio", unit.id, f"Invalid reduced {kind} ratio")
    return Fraction(numerator, denominator)


def chain_identity(unit_id: UUID, units: dict[UUID, Unit]) -> tuple[UUID, Fraction, Fraction]:
    """Validate the chain and return its root ID and exact affine transform to that root."""
    seen: set[UUID] = set()
    factor, offset = Fraction(1), Fraction(0)
    current_id = unit_id
    while True:
        if current_id in seen:
            raise InvalidChain("unit_cycle", current_id, "The base-unit chain contains a cycle")
        seen.add(current_id)
        unit = units.get(current_id)
        if unit is None:
            raise InvalidChain("unit_missing", current_id, "The unit or its parent is missing")
        step_factor = conversion_ratio(unit, "factor")
        step_offset = conversion_ratio(unit, "offset")
        if unit.base_unit_id is None:
            if step_factor not in (None, 1) or step_offset not in (None, 0):
                raise InvalidChain(
                    "root_transform", unit.id, "A root unit must describe the identity transform"
                )
            return unit.id, factor, offset
        if step_factor in (None, 0):
            raise InvalidChain(
                "unit_factor_missing", unit.id, "A derived unit needs a nonzero factor"
            )
        factor *= step_factor
        offset = offset * step_factor + (step_offset or 0)
        current_id = unit.base_unit_id
