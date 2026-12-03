"""Which species an amount and a mass of a metric's value convert through (#2510).

The unit catalogue holds no factor between moles and grams: that factor is the molar mass
of a species. A molar root and a mass root pair when they differ only in the amount, as
``mM`` and ``g/L`` do, and the pair's scale is the moles in one of the molar root.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.composition import Formula, molar_mass
from app.models.domain import Species

METRIC_SPECIES_MISSING = "metric_species_missing"
SPECIES_FORMULA_MISSING = "species_formula_missing"
REPORTED_AS_NOT_CONVERTIBLE = "reported_as_not_convertible"

MOLAR_ROOTS: Mapping[str, tuple[str, Fraction]] = {"mM": ("g/L", Fraction(1, 1000))}

type Formulas = Mapping[str, Formula | None]


@dataclass(frozen=True)
class RootPair:
    """How a value in one root of a pair becomes a value in the other."""

    moles_per_molar_unit: Fraction
    to_mass: bool

    def grams_per_molar_unit(self, molar_mass: float) -> Fraction:
        """Return grams in one unit of the molar root for the given molar mass."""
        return Fraction(molar_mass) * self.moles_per_molar_unit


@dataclass(frozen=True)
class SpeciesBasis:
    """The species a value converts through, by its code and formula."""

    species: str
    formula: Formula

    @property
    def molar_mass(self) -> float:
        """Grams per mole of the formula."""
        return molar_mass(self.formula)


class SpeciesBasisMissing(Exception):
    """A metric's value has no species to convert through, with the reason and the species."""

    def __init__(self, reason: str, species: str | None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.species = species


def root_pair(source_root: str, target_root: str) -> RootPair | None:
    """Return the pair a source root and a target root form, or None when they form none."""
    for molar, (mass, scale) in MOLAR_ROOTS.items():
        if (source_root, target_root) == (molar, mass):
            return RootPair(scale, to_mass=True)
        if (source_root, target_root) == (mass, molar):
            return RootPair(scale, to_mass=False)
    return None


def paired_root(root: str) -> str | None:
    """Return the root a root pairs with, or None when it pairs with none."""
    for molar, (mass, _) in MOLAR_ROOTS.items():
        if root == molar:
            return mass
        if root == mass:
            return molar
    return None


def _one_mole_each(species: Formula, basis: Formula) -> bool:
    counted = [element for element in basis.elements if element not in ("H", "O")]
    return bool(counted) and all(
        math.isclose(species.elements.get(element, 0), basis.elements[element])
        for element in counted
    )


def species_basis(species: str | None, reported_as: str | None, formulas: Formulas) -> SpeciesBasis:
    """Return the species a metric's value is stated as, with its formula.

    A metric reported as another species converts through that one, when a mole of its own
    species holds one mole of it. H and O are not counted, as a species can take up a
    proton or water to give another, as ammonia gives ammonium.

    Raises:
        SpeciesBasisMissing: the metric names no species, a species it names has no
            formula, or a mole of its species does not hold exactly one of its basis.
    """
    if species is None:
        raise SpeciesBasisMissing(METRIC_SPECIES_MISSING, None)
    own = formulas.get(species)
    if own is None:
        raise SpeciesBasisMissing(SPECIES_FORMULA_MISSING, species)
    if reported_as is None:
        return SpeciesBasis(species, own)
    basis = formulas.get(reported_as)
    if basis is None:
        raise SpeciesBasisMissing(SPECIES_FORMULA_MISSING, reported_as)
    if not _one_mole_each(own, basis):
        raise SpeciesBasisMissing(REPORTED_AS_NOT_CONVERTIBLE, reported_as)
    return SpeciesBasis(reported_as, basis)


def load_species_rows(db: Session, codes: Collection[str]) -> dict[str, Species]:
    """Read the current definitions for the named species."""
    if not codes:
        return {}
    return {
        row.code: row
        for row in db.scalars(
            select(Species).where(Species.code.in_(codes)).execution_options(populate_existing=True)
        )
    }
