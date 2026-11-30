"""Chemical composition: formulas, molar mass, element content and degree of reduction.

The only product code that holds atomic masses or reads a formula. The atomic masses are
the CIAAW Abridged Standard Atomic Weights 2024
(https://www.ciaaw.org/abridged-atomic-weights.htm). The degree of reduction counts
electrons against CO2, H2O, NH3, phosphate and sulfate; a run whose nitrogen source is
nitrate needs a different reference.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from app.kernel.refusals import CodedError

FORMULA_INVALID = "formula_invalid"

_STANDARD_ATOMIC_WEIGHTS: Mapping[str, float] = {
    "H": 1.0080,
    "He": 4.0026,
    "Li": 6.94,
    "Be": 9.0122,
    "B": 10.81,
    "C": 12.011,
    "N": 14.007,
    "O": 15.999,
    "F": 18.998,
    "Ne": 20.180,
    "Na": 22.990,
    "Mg": 24.305,
    "Al": 26.982,
    "Si": 28.085,
    "P": 30.974,
    "S": 32.06,
    "Cl": 35.45,
    "Ar": 39.95,
    "K": 39.098,
    "Ca": 40.078,
    "Sc": 44.956,
    "Ti": 47.867,
    "V": 50.942,
    "Cr": 51.996,
    "Mn": 54.938,
    "Fe": 55.845,
    "Co": 58.933,
    "Ni": 58.693,
    "Cu": 63.546,
    "Zn": 65.38,
    "Ga": 69.723,
    "Ge": 72.630,
    "As": 74.922,
    "Se": 78.971,
    "Br": 79.904,
    "Kr": 83.798,
    "Rb": 85.468,
    "Sr": 87.62,
    "Y": 88.906,
    "Zr": 91.222,
    "Nb": 92.906,
    "Mo": 95.95,
    "Ru": 101.07,
    "Rh": 102.91,
    "Pd": 106.42,
    "Ag": 107.87,
    "Cd": 112.41,
    "In": 114.82,
    "Sn": 118.71,
    "Sb": 121.76,
    "Te": 127.60,
    "I": 126.90,
    "Xe": 131.29,
    "Cs": 132.91,
    "Ba": 137.33,
    "La": 138.91,
    "Ce": 140.12,
    "Pr": 140.91,
    "Nd": 144.24,
    "Sm": 150.36,
    "Eu": 151.96,
    "Gd": 157.25,
    "Tb": 158.93,
    "Dy": 162.50,
    "Ho": 164.93,
    "Er": 167.26,
    "Tm": 168.93,
    "Yb": 173.05,
    "Lu": 174.97,
    "Hf": 178.49,
    "Ta": 180.95,
    "W": 183.84,
    "Re": 186.21,
    "Os": 190.23,
    "Ir": 192.22,
    "Pt": 195.08,
    "Au": 196.97,
    "Hg": 200.59,
    "Tl": 204.38,
    "Pb": 207.2,
    "Bi": 208.98,
    "Th": 232.04,
    "Pa": 231.04,
    "U": 238.03,
}

_VALENCE: Mapping[str, int] = {
    "C": 4,
    "H": 1,
    "O": -2,
    "N": -3,
    "P": 5,
    "S": 6,
    "K": 1,
    "Na": 1,
    "Mg": 2,
    "Ca": 2,
    "Cl": -1,
}

_SEPARATORS = frozenset("·*.")
_WHOLE_COUNT = re.compile(r"[0-9]+")
_DECIMAL_COUNT = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_PER_CARBON_MOLE = "an empirical formula is written per carbon mole"
_NOT_AN_ELEMENT = "is not an element with a standard atomic weight"


class FormulaKind(StrEnum):
    """How a formula's dots and counts are read.

    A molecular formula has whole-number counts and parentheses, and ``·``, ``*`` or
    ``.`` separate a part such as the water of a hydrate. An empirical formula is written
    per carbon mole: decimal counts, each element once, no parentheses or separators.
    """

    MOLECULAR = "molecular"
    EMPIRICAL = "empirical"


class FormulaError(CodedError, ValueError):
    """A formula the module cannot read, with the token at fault, where it is and why."""

    def __init__(self, formula: str, position: int, token: str, reason: str) -> None:
        super().__init__(
            f"formula {formula!r}: {token!r} at position {position} {reason}",
            code=FORMULA_INVALID,
            context={"formula": formula, "token": token, "position": position, "reason": reason},
        )


@dataclass(frozen=True)
class Formula:
    """A composition read from a formula: moles of each element per mole, charge and ash.

    For an empirical formula a mole is a carbon mole. The ash fraction is the share of dry
    mass the formula does not describe.
    """

    elements: Mapping[str, float]
    charge: int = 0
    ash_fraction: float = 0.0

    def __post_init__(self) -> None:
        """Refuse an unknown element, a count not above zero or an ash fraction outside [0, 1)."""
        if not self.elements:
            raise ValueError("a formula names at least one element")
        for element, count in self.elements.items():
            _atomic_weight(element)
            if not 0 < count < math.inf:
                raise ValueError(f"count {count!r} of {element} is not a finite number above zero")
        if not 0 <= self.ash_fraction < 1:
            raise ValueError(f"ash fraction {self.ash_fraction!r} is outside [0, 1)")


@dataclass(frozen=True)
class ElementFractions:
    """A composition with no formula: grams of each stated element per gram of ingredient."""

    grams_per_gram: Mapping[str, float]

    def __post_init__(self) -> None:
        """Refuse an unknown element, a fraction outside [0, 1] or fractions summing above 1."""
        for element, fraction in self.grams_per_gram.items():
            _atomic_weight(element)
            if not 0 <= fraction <= 1:
                raise ValueError(f"{element} fraction {fraction!r} is outside [0, 1]")
        if sum(self.grams_per_gram.values()) > 1:
            raise ValueError("element fractions sum to more than one gram per gram")


type Composition = Formula | ElementFractions


def read_formula(
    text: str, kind: FormulaKind, *, charge: int = 0, ash_fraction: float = 0.0
) -> Formula:
    """Read a formula of the given kind, with the charge and ash fraction stated beside it.

    Raises:
        FormulaError: If the text is not a formula of that kind.
        ValueError: If the ash fraction is outside [0, 1) or is given for a molecular formula.
    """
    match kind:
        case FormulaKind.MOLECULAR:
            if ash_fraction:
                raise ValueError("an ash fraction belongs to an empirical formula")
            return Formula(_molecular(text), charge)
        case FormulaKind.EMPIRICAL:
            return Formula(_empirical(text), charge, ash_fraction)


def molar_mass(formula: Formula) -> float:
    """Return grams per mole: the formula's mass over the share of dry mass it describes."""
    mass = sum(_STANDARD_ATOMIC_WEIGHTS[e] * n for e, n in formula.elements.items())
    return mass / (1 - formula.ash_fraction)


def element_mass_fraction(composition: Composition, element: str) -> float | None:
    """Return grams of the element per gram, or None when element fractions do not state it."""
    weight = _atomic_weight(element)
    if isinstance(composition, ElementFractions):
        return composition.grams_per_gram.get(element)
    return weight * composition.elements.get(element, 0) / molar_mass(composition)


def element_moles_per_gram(composition: Composition, element: str) -> float | None:
    """Return moles of the element per gram, or None when element fractions do not state it."""
    fraction = element_mass_fraction(composition, element)
    return None if fraction is None else fraction / _atomic_weight(element)


def degree_of_reduction(composition: Composition) -> float | None:
    """Return moles of electrons per mole: ``4C + H - 2O - 3N + 5P + 6S - charge``.

    K, Na, Mg, Ca and Cl count by their fixed valence, so a salt such as KH2PO4 comes to
    zero. None for element fractions, and for a formula with any other element.
    """
    if isinstance(composition, ElementFractions):
        return None
    if not composition.elements.keys() <= _VALENCE.keys():
        return None
    return sum(_VALENCE[e] * n for e, n in composition.elements.items()) - composition.charge


def electrons_per_gram(composition: Composition) -> float | None:
    """Return moles of electrons per gram, or None when the composition has no electron content."""
    if isinstance(composition, ElementFractions):
        return None
    degree = degree_of_reduction(composition)
    return None if degree is None else degree / molar_mass(composition)


def mass_from_amount(formula: Formula, moles: float) -> float:
    """Return the grams of ``moles`` of the formula."""
    return moles * molar_mass(formula)


def species_fraction(ingredient: Formula, species: Formula, moles: float) -> float:
    """Return grams of the species in one gram of an ingredient that gives ``moles`` of it per mole.

    Raises:
        ValueError: If ``moles`` is not above zero, or the ingredient holds less of an
            element than that many moles of the species carry.
    """
    if not 0 < moles < math.inf:
        raise ValueError(f"moles of species per mole of ingredient {moles!r} is not above zero")
    for element, count in species.elements.items():
        # H and O are not checked: an ingredient can give a species by taking up a proton
        # or water, as ammonia gives ammonium.
        if element in ("H", "O"):
            continue
        held = ingredient.elements.get(element, 0)
        if count * moles > held * (1 + 1e-9):
            raise ValueError(
                f"{moles:g} mol of the species carry {count * moles:g} {element} per mole of "
                f"ingredient, which holds {held:g}"
            )
    return mass_from_amount(species, moles) / molar_mass(ingredient)


def yield_ceiling_g_per_g(product: Composition, substrate: Composition) -> float | None:
    """Return the most grams of product one gram of substrate can give by the electron balance.

    None when either has no electron content or is not reduced, so the balance sets no
    ceiling.
    """
    product_electrons = electrons_per_gram(product)
    substrate_electrons = electrons_per_gram(substrate)
    if product_electrons is None or substrate_electrons is None:
        return None
    if product_electrons <= 0 or substrate_electrons <= 0:
        return None
    return substrate_electrons / product_electrons


def _atomic_weight(element: str) -> float:
    """Return the standard atomic weight of an element symbol, refusing any other text."""
    weight = _STANDARD_ATOMIC_WEIGHTS.get(element)
    if weight is None:
        raise ValueError(f"{element!r} {_NOT_AN_ELEMENT}")
    return weight


def _molecular(text: str) -> dict[str, float]:
    """Read a molecular formula: parts joined by separators, each with an optional multiplier."""
    if not text:
        raise FormulaError(text, 0, text, "is empty; a formula names at least one element")
    total: dict[str, float] = {}
    start = 0
    while True:
        multiplier, position = _count(text, start, _WHOLE_COUNT)
        part, position = _group(text, position, None)
        if not part:
            raise FormulaError(
                text, start, text[start : position + 1], "begins a part that names no element"
            )
        for element, count in part.items():
            total[element] = total.get(element, 0) + count * multiplier
        if position == len(text):
            return total
        start = position + 1
        if start == len(text):
            raise FormulaError(text, position, text[position], "ends the formula; it joins parts")


def _group(text: str, position: int, opened_at: int | None) -> tuple[dict[str, float], int]:
    """Read elements and parenthesised groups up to the end, a separator or the closing ``)``."""
    counts: dict[str, float] = {}
    while position < len(text):
        char = text[position]
        if char == ")":
            if opened_at is None:
                raise FormulaError(text, position, char, "closes no '('")
            return counts, position
        if char in _SEPARATORS:
            if opened_at is not None:
                raise FormulaError(text, position, char, "joins parts and cannot stand inside '('")
            return counts, position
        if char == "(":
            inner, close = _group(text, position + 1, position)
            if not inner:
                raise FormulaError(text, position, text[position : close + 1], "holds no element")
            multiplier, position = _count(text, close + 1, _WHOLE_COUNT)
            for element, count in inner.items():
                counts[element] = counts.get(element, 0) + count * multiplier
            continue
        element, position = _element(text, position)
        count, position = _count(text, position, _WHOLE_COUNT)
        counts[element] = counts.get(element, 0) + count
    if opened_at is not None:
        raise FormulaError(text, opened_at, "(", "is never closed")
    return counts, position


def _empirical(text: str) -> dict[str, float]:
    """Read an empirical formula: each element once with a decimal count, one carbon."""
    if not text:
        raise FormulaError(text, 0, text, "is empty; a formula names at least one element")
    counts: dict[str, float] = {}
    carbon = (0, 0)
    position = 0
    while position < len(text):
        char = text[position]
        if char in _SEPARATORS or char in "()":
            raise FormulaError(text, position, char, "is not read in an empirical formula")
        element, end = _element(text, position)
        if element in counts:
            raise FormulaError(text, position, element, "appears twice; each element appears once")
        start = position
        counts[element], position = _count(text, end, _DECIMAL_COUNT)
        if element == "C":
            carbon = (start, position)
    if "C" not in counts:
        raise FormulaError(text, 0, text, f"names no carbon; {_PER_CARBON_MOLE}")
    if counts["C"] != 1:
        raise FormulaError(
            text, carbon[0], text[carbon[0] : carbon[1]], f"is not one carbon; {_PER_CARBON_MOLE}"
        )
    return counts


def _element(text: str, position: int) -> tuple[str, int]:
    """Read the element symbol at ``position`` and return it with the position after it."""
    char = text[position]
    if not (char.isascii() and char.isupper()):
        raise FormulaError(text, position, char, _unreadable(char))
    end = position + 1
    if end < len(text) and text[end].isascii() and text[end].islower():
        end += 1
    symbol = text[position:end]
    if symbol not in _STANDARD_ATOMIC_WEIGHTS:
        raise FormulaError(text, position, symbol, _NOT_AN_ELEMENT)
    return symbol, end


def _count(text: str, position: int, pattern: re.Pattern[str]) -> tuple[float, int]:
    """Read the count at ``position``, 1 when there is none, and return the position after it."""
    match = pattern.match(text, position)
    if match is None:
        return 1, position
    count = float(match.group()) if "." in match.group() else int(match.group())
    if count == 0:
        raise FormulaError(text, position, match.group(), "is a count, and a count is above zero")
    return count, match.end()


def _unreadable(char: str) -> str:
    """Return why a character cannot start an element symbol."""
    if char.isspace():
        return "is a space; a formula has none"
    if char in "+-":
        return "is a charge sign; the charge is stated beside the formula"
    if char in "0123456789":
        return "is a count with no element or ')' before it"
    if char.isascii() and char.islower():
        return "starts no element; a symbol starts with a capital letter"
    return "is not read in a formula"
