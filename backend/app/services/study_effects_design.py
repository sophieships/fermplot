"""Code planned Effects levels and build model rows."""

import math
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from decimal import Decimal, localcontext
from itertools import combinations, product

import numpy as np

from app.core.study_levels import ordered_study_levels
from app.schemas.study_effects import EffectsCategoricalCoding, EffectsNumericCoding

Level = str | None


class CellBudgetExceeded(Exception):
    """The fitted design needs more reported cells and contrasts than the caller can accept."""


def numeric_coding_from_design(
    names: Sequence[str],
    points: Sequence[tuple[str, ...]],
    numeric_factors: Collection[str],
    *,
    categorical_refused: Callable[[], bool],
) -> frozenset[str]:
    """Code two-level factors and allow incomplete crossings when categories cannot fit."""
    eligible = {i for i, name in enumerate(names) if name in numeric_factors}
    counts = [len({point[i] for point in points}) for i in range(len(names))]
    numeric = {i for i in eligible if counts[i] == 2}
    incomplete = set()
    for a, b in combinations(range(len(names)), 2):
        candidates = eligible.intersection((a, b)) - numeric
        if candidates and len({(point[a], point[b]) for point in points}) < counts[a] * counts[b]:
            incomplete.update(candidates)
    if incomplete and categorical_refused():
        numeric.update(incomplete)
    return frozenset(names[i] for i in numeric)


def _numeric_codes(levels: tuple[str, ...]) -> tuple[Decimal, Decimal, dict[str, float]]:
    numbers = tuple(map(Decimal, levels))
    low, high = min(numbers), max(numbers)
    with localcontext() as context:
        context.prec = max(
            context.prec,
            max(number.adjusted() for number in numbers)
            - min(number.adjusted() - len(number.as_tuple().digits) + 1 for number in numbers)
            + 2,
        )
        half_range = (high - low) / 2
        center = low + half_range
        return (
            center,
            half_range,
            {
                level: float((number - center) / half_range)
                for level, number in zip(levels, numbers, strict=True)
            },
        )


class EffectsDesign:
    """The block and factor bases and the monomials in an Effects model."""

    def __init__(
        self,
        planned: Sequence[tuple[Level, tuple[str, ...]]],
        factors: tuple[str, ...],
        numeric_factors: Collection[str],
        *,
        interactions: bool = True,
        quadratic: bool = False,
    ) -> None:
        labels = {block for block, _ in planned}
        unblocked: tuple[Level, ...] = (None,) if None in labels else ()
        block_levels = unblocked + ordered_study_levels(
            {label for label in labels if label is not None}
        )
        self.blocked = len(block_levels) > 1
        self.offset = int(self.blocked)
        self.factors = factors
        self.levels = [
            ordered_study_levels({levels[i] for _, levels in planned}) for i in range(len(factors))
        ]
        self.variables: list[tuple[Level, ...]] = [block_levels] if self.blocked else []
        self.variables += self.levels
        self.codes: dict[int, dict[str, float]] = {}
        self.coding: dict[str, EffectsNumericCoding | EffectsCategoricalCoding] = {}
        for i, (name, levels) in enumerate(
            zip(factors, self.levels, strict=True), start=self.offset
        ):
            if name in numeric_factors:
                center, half_range, codes = _numeric_codes(levels)
                self.codes[i] = codes
                self.coding[name] = EffectsNumericCoding(
                    kind="numeric", center=center, half_range=half_range, unit=None
                )
            else:
                self.coding[name] = EffectsCategoricalCoding(kind="categorical")
        indices = range(self.offset, len(self.variables))
        self.categorical = tuple(i for i in indices if i not in self.codes)
        self.terms: list[tuple[int, ...]] = [(0,)] if self.blocked else []
        self.terms += [(index,) for index in indices]
        if interactions:
            self.terms += combinations(indices, 2)
        if quadratic:
            self.terms += [(index, index) for index in self.codes]
        self.powers = [Counter(term) for term in self.terms]
        self.ends, end = [], 1
        for term in self.terms:
            end += math.prod(1 if v in self.codes else len(self.variables[v]) - 1 for v in term)
            self.ends.append(end)

    def values(self, block: Level, levels: tuple[str, ...]) -> tuple[Level, ...]:
        """Put a modeled block before the factor levels."""
        return (block, *levels) if self.blocked else levels

    def names(self, term: Sequence[int]) -> tuple[str, ...]:
        """Name a term's factors."""
        return tuple(self.factors[v - self.offset] for v in term if v >= self.offset)

    def factor(self, variable: int) -> str | None:
        """Name a model variable, with no name for the block."""
        return None if variable < self.offset else self.factors[variable - self.offset]

    def row(self, fixed: Mapping[int, Level], *, through: int | None = None) -> np.ndarray:
        """Build a row with unfixed variables averaged equally over their planned levels."""

        def basis(variable: int, power: int = 1) -> tuple[float, ...]:
            levels = self.variables[variable]
            if (codes := self.codes.get(variable)) is not None:
                if variable not in fixed:
                    return (math.fsum(code**power for code in codes.values()) / len(codes),)
                level = fixed[variable]
                assert level is not None
                return (codes[level] ** power,)
            if variable not in fixed:
                return (1 / len(levels),) * (len(levels) - 1)
            return tuple(float(fixed[variable] == level) for level in levels[1:])

        bases = [basis(i) for i in range(len(self.variables))]
        values = [1.0]
        for term in self.terms[:through]:
            if len(term) == 2 and term[0] == term[1]:
                values.extend(basis(term[0], 2))
            else:
                values.extend(math.prod(combo) for combo in product(*(bases[v] for v in term)))
        return np.array(values)

    def columns(self, index: int) -> list[int]:
        """Return a term's column indices."""
        return list(range(self.ends[index - 1] if index else 1, self.ends[index]))

    def coded_point(self, levels: tuple[str, ...]) -> list[str | float]:
        """Return one coded coordinate per factor in order."""
        return [
            self.codes[i][level] if i in self.codes else level
            for i, level in enumerate(levels, start=self.offset)
        ]
