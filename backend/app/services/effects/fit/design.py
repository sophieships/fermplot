"""Code planned Effects levels and build model rows."""

import copy
import math
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from fractions import Fraction
from functools import cached_property
from itertools import combinations, product

import numpy as np

from app.core.numeric_coding import coded_coordinate
from app.core.study_levels import ordered_study_levels, study_level_label
from app.schemas.study_effects import EffectsCategoricalCoding, EffectsNumericCoding

Level = str | None


@dataclass(frozen=True, slots=True)
class StudyUnit:
    """One independent unit: its block, its level of each factor and its values.

    ``responses`` holds one value per run the unit combines, or a single value; ``None``
    marks a missing value. ``replicates_declared`` is false when the study does not say
    whether the unit is independent. Non-finite values are accepted here and
    refused by the fit.
    """

    unit_id: str
    block: str | None
    levels: Mapping[str, str]
    responses: Sequence[float | None]
    replicates_declared: bool
    center: bool = False
    whole_plot_label: str | None = None

    def __post_init__(self) -> None:
        """Store a tuple and a copy; reject a value that is not a number or a non-text level."""
        responses = tuple(self.responses)
        for value in responses:
            if isinstance(value, bool) or not isinstance(value, int | float | None):
                raise ValueError(f"unit {self.unit_id}: a response must be a number or None")
        if not all(isinstance(level, str) for level in self.levels.values()):
            raise ValueError(f"unit {self.unit_id}: a factor level must be text")
        object.__setattr__(self, "responses", responses)
        object.__setattr__(self, "levels", dict(self.levels))


def check_study_units(units: Sequence[StudyUnit], factors: tuple[str, ...]) -> None:
    """Require distinct factor and unit identities and a complete level mapping."""
    if not factors or len(set(factors)) != len(factors):
        raise ValueError("factors must be at least one name, each named once")
    if len({unit.unit_id for unit in units}) != len(units):
        raise ValueError("unit ids must be distinct")
    for unit in units:
        if set(unit.levels) != set(factors):
            raise ValueError(f"unit {unit.unit_id} must have one level for each factor")


class CellBudgetExceeded(Exception):
    """The fitted design needs more reported cells and contrasts than the caller can accept."""


@dataclass(frozen=True, slots=True)
class EffectsDesignShape:
    """Design features that select a coding basis and starting model."""

    response_surface: bool = False
    definitive_screening: bool = False
    factorial_levels: dict[str, tuple[str, str]] = field(default_factory=dict)


def effects_design_shape(
    names: Sequence[str], points: Sequence[tuple[str, ...]], numeric_factors: Collection[str]
) -> EffectsDesignShape:
    """Recognize response-surface and definitive screening layouts on quantitative axes."""
    indices = [i for i, name in enumerate(names) if name in numeric_factors]
    width = len(indices)
    if width < 2:
        return EffectsDesignShape()
    levels = [ordered_study_levels({point[i] for point in points}) for i in indices]
    sizes = [len(axis) for axis in levels]
    if any(size not in (3, 5) for size in sizes):
        return EffectsDesignShape()
    codes = [_numeric_codes(axis)[2] for axis in levels]
    if any(
        abs(axis_codes[low] + axis_codes[high]) > 1e-9
        for axis, axis_codes in zip(levels, codes, strict=True)
        for low, high in zip(axis, reversed(axis), strict=True)
    ):
        return EffectsDesignShape()

    positions = [
        dict(zip(axis, range(-(size // 2), size // 2 + 1), strict=True))
        for axis, size in zip(levels, sizes, strict=True)
    ]
    rows = {
        tuple(axis[point[i]] for i, axis in zip(indices, positions, strict=True))
        for point in points
    }
    rows.discard((0,) * width)
    axial = {
        (0,) * i + (sign * (size // 2),) + (0,) * (width - i - 1)
        for i, size in enumerate(sizes)
        for sign in (-1, 1)
    }
    corners = rows - axial
    if (
        (width > 2 or 5 in sizes)
        and axial <= rows
        and corners
        and all(all(abs(value) == 1 for value in corner) for corner in corners)
    ):
        return EffectsDesignShape(
            response_surface=True,
            factorial_levels={
                names[i]: (axis[size // 2 - 1], axis[size // 2 + 1])
                for i, axis, size in zip(indices, levels, sizes, strict=True)
            },
        )
    if width < 3 or 5 in sizes:
        return EffectsDesignShape()

    groups = Counter(tuple(bool(value) for value in row) for row in rows)
    active_counts = {sum(group) for group in groups}
    if (
        len(active_counts) == 1
        and 1 < min(active_counts) < width
        and all(count == 2 ** sum(group) for group, count in groups.items())
    ):
        return EffectsDesignShape(response_surface=True)
    return EffectsDesignShape(
        definitive_screening=(
            all(row.count(0) <= 1 and tuple(-value for value in row) in rows for row in rows)
            and all(axis.count(0) == 2 for axis in zip(*rows, strict=True))
        )
    )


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


def _numeric_codes(
    levels: tuple[str, ...], basis: tuple[str, str] | None = None
) -> tuple[Decimal, Decimal, dict[str, float]]:
    numbers = tuple(map(Decimal, levels))
    low, high = (min(numbers), max(numbers)) if basis is None else tuple(map(Decimal, basis))
    values = (*numbers, low, high)
    with localcontext() as context:
        context.prec = max(
            context.prec,
            max(number.adjusted() for number in values)
            - min(number.adjusted() - len(number.as_tuple().digits) + 1 for number in values)
            + 2,
        )
        half_range = (high - low) / 2
        center = low + half_range
    return (
        center,
        half_range,
        {
            level: coded_coordinate(number, center, half_range)
            for level, number in zip(levels, numbers, strict=True)
        },
    )


def coded_value(coding: EffectsNumericCoding, natural: Decimal) -> float:
    """Convert a planned numeric value to its fitted coordinate."""
    return coded_coordinate(natural, coding.center, coding.half_range)


def planned_value(codes: Mapping[str, float], coded: float, natural: Decimal) -> Decimal:
    """Keep the entered decimal when it shares the fitted coordinate of an inverse value."""
    levels = [Decimal(level) for level, code in codes.items() if code == coded]
    return levels[0] if levels and natural not in levels else natural


def natural_value(coding: EffectsNumericCoding, coded: float) -> Decimal:
    """Return the shortest decimal in planned units that has exactly this fitted coordinate.

    Rounding a setting can move it across a strict limit, so the decimal must code back unchanged.

    Raises:
        ArithmeticError: The planned setting cannot reproduce a finite coordinate.
    """
    if coded == 0:
        return coding.center
    half_range = Fraction(coding.half_range)
    exact = Fraction(coding.center) + half_range * Fraction(coded)
    # Start coarser than the rounding interval and refine until a decimal lies inside it.
    # A power of two can have different spacings on its two sides.
    spacing = half_range * Fraction(math.ulp(coded))
    order = Decimal(spacing.denominator).adjusted() - Decimal(spacing.numerator).adjusted()
    for places in range(order - 2, order + 3):
        units = exact * Fraction(10) ** places
        for whole in (round(units), math.floor(units), math.ceil(units)):
            natural = Decimal(study_level_label(f"{whole}E{-places}"))
            if coded_value(coding, natural) == coded:
                return natural
    raise ArithmeticError("No decimal setting reproduces this coordinate")


def binary_weights(row: Sequence[Fraction]) -> tuple[np.ndarray, np.ndarray]:
    """Round exact weights such as one third to binary64 and keep what rounding removed."""
    high = [float(value) for value in row]
    return np.array(high), np.array(
        [float(v - Fraction(h)) for v, h in zip(row, high, strict=True)]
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
        factorial_levels: Mapping[str, tuple[str, str]] | None = None,
        model_factors: Collection[str] = (),
        interaction_factors: Collection[str] = (),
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
            if name in numeric_factors and len(levels) >= 2:
                basis = factorial_levels.get(name) if factorial_levels is not None else None
                center, half_range, codes = _numeric_codes(levels, basis)
                self.codes[i] = codes
                self.coding[name] = EffectsNumericCoding(
                    kind="numeric", center=center, half_range=half_range, unit=None
                )
            else:
                self.coding[name] = EffectsCategoricalCoding(kind="categorical")
        indices = range(self.offset, len(self.variables))
        self.categorical = tuple(i for i in indices if i not in self.codes)
        modeled = [i for i in indices if not model_factors or self.factor(i) in model_factors]
        self.terms: list[tuple[int, ...]] = [(0,)] if self.blocked else []
        self.terms += [(index,) for index in modeled]
        if interactions:
            paired = [
                i
                for i in modeled
                if not interaction_factors or self.factor(i) in interaction_factors
            ]
            self.terms += combinations(paired, 2)
        if quadratic:
            self.terms += [(index, index) for index in modeled if index in self.codes]
        self.powers = [Counter(term) for term in self.terms]
        self._averages: dict[tuple[object, ...], list[Fraction]] = {}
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

    def basis(
        self, variable: int, fixed: Mapping[int, Level | float], *, square: bool = False
    ) -> tuple[float, ...]:
        """Code one variable, averaging over its planned levels if unfixed."""
        levels = self.variables[variable]
        if (codes := self.codes.get(variable)) is not None:
            if variable not in fixed:
                terms = (x * x for x in codes.values()) if square else codes.values()
                return (math.fsum(terms) / len(codes),)
            level = fixed[variable]
            assert level is not None
            code = codes[level] if isinstance(level, str) else level
            return (code * code if square else code,)
        if variable not in fixed:
            return (1 / len(levels),) * (len(levels) - 1)
        return tuple(int(fixed[variable] == level) for level in levels[1:])

    def row(self, fixed: Mapping[int, Level | float], *, through: int | None = None) -> np.ndarray:
        """Build a row from levels or numeric codes, averaging unfixed variables equally."""
        values = [1.0]
        for term in self.terms[:through]:
            values.extend(self._term_values(term, fixed))
        return np.array(values)

    def _term_values(
        self, term: tuple[int, ...], fixed: Mapping[int, Level | float]
    ) -> Sequence[float]:
        if len(term) == 2 and term[0] == term[1]:
            return self.basis(term[0], fixed, square=True)
        return [math.prod(combo) for combo in product(*(self.basis(v, fixed) for v in term))]

    def exact_row(self, fixed: Mapping[int, Level | float]) -> list[Fraction]:
        """Average the binary64 rows over the unfixed variables' levels without rounding."""
        values = [Fraction(1)]
        for term in self.terms:
            if all(v in fixed for v in term):
                values.extend(map(Fraction, self._term_values(term, fixed)))
            else:
                values.extend(self._term_average(term, {v: fixed[v] for v in term if v in fixed}))
        return values

    def exact_contrast(self, variable: int, level: Level, reference: Level) -> list[Fraction]:
        """Keep equal weights such as one third exact through subtraction."""
        a = self.exact_row({variable: level})
        b = self.exact_row({variable: reference})
        return [x - y for x, y in zip(a, b, strict=True)]

    @cached_property
    def entered_codes(self) -> dict[int, dict[str, Fraction]]:
        """Keep the exact planned codes for checking the effect of level rounding."""
        codes = {}
        for variable, levels in self.codes.items():
            coding = self.coding[self.factors[variable - self.offset]]
            assert isinstance(coding, EffectsNumericCoding)
            center, half_range = Fraction(coding.center), Fraction(coding.half_range)
            codes[variable] = {
                level: (Fraction(Decimal(level)) - center) / half_range for level in levels
            }
        return codes

    @cached_property
    def integer_coding(self) -> tuple[dict[int, int], dict[int, dict[str, float]]]:
        """Scale each entered axis to integers with a common denominator."""
        scales = {}
        codes: dict[int, dict[str, float]] = {}
        for variable, levels in self.entered_codes.items():
            scale = math.lcm(*(value.denominator for value in levels.values()))
            scales[variable] = scale
            codes[variable] = {level: int(value * scale) for level, value in levels.items()}
        return scales, codes

    @cached_property
    def has_rounded_terms(self) -> bool:
        """Whether a code, square or interaction changes on the way to the fitted rows."""
        codes = self.entered_codes
        if codes != self.codes:
            return True
        for term in self.terms:
            if len(term) != 2 or any(v not in codes for v in term):
                continue
            a, b = term
            if a == b:
                if any(x * x != float(x) * float(x) for x in codes[a].values()):
                    return True
            elif any(
                x * y != float(x) * float(y)
                for x, y in product(codes[a].values(), codes[b].values())
            ):
                return True
        return False

    @cached_property
    def unrounded(self) -> "EffectsDesign | None":
        """Return the model on integer codes when a code or product was rounded.

        A factor's integer codes are its unrounded codes times one constant. The scaled
        columns span the same model, so they have the same fitted means.
        """
        if not self.has_rounded_terms:
            return None
        design = copy.copy(self)
        design.codes, design._averages = self.integer_coding[1], {}
        return design

    def fitted_levels(self, row: Sequence[float]) -> dict[int, Level]:
        """Read the modeled levels of a planned setting back from its model row."""
        fixed: dict[int, Level] = {}
        for index, term in enumerate(self.terms):
            if len(term) == 1:
                (variable,) = term
                columns = [row[i] for i in self.columns(index)]
                candidates = self.codes.get(variable, self.variables[variable])
                fixed[variable] = next(
                    level
                    for level in candidates
                    if list(self.basis(variable, {variable: level})) == columns
                )
        return fixed

    def _term_average(
        self, term: tuple[int, ...], fixed: Mapping[int, Level | float]
    ) -> list[Fraction]:
        # Cells that share this term's fixed levels share its average over the others.
        key = (term, *fixed.items())
        if (average := self._averages.get(key)) is None:
            free = sorted({v for v in term if v not in fixed})
            rows = [
                self._term_values(term, {**fixed, **dict(zip(free, levels, strict=True))})
                for levels in product(*(self.variables[v] for v in free))
            ]
            average = [
                sum(map(Fraction, column), Fraction()) / len(rows)
                for column in zip(*rows, strict=True)
            ]
            self._averages[key] = average
        return average

    def columns(self, index: int) -> list[int]:
        """Return a term's column indices."""
        return list(range(self.ends[index - 1] if index else 1, self.ends[index]))

    def coded_point(self, levels: tuple[str, ...]) -> list[str | float]:
        """Return one coded coordinate per factor in order."""
        return [
            self.codes[i][level] if i in self.codes else level
            for i, level in enumerate(levels, start=self.offset)
        ]
