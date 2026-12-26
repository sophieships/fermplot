"""Round a fit without residual variance once, and settle contacts that rounding creates."""

import math
from collections.abc import Collection, Mapping, Sequence
from decimal import Context, Decimal
from fractions import Fraction
from functools import cached_property
from itertools import pairwise, product

import numpy as np

from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.measurements import ReadingMeans, reported_exp
from app.services.effects.fit.term_precision import RECHECK
from app.services.exact_design import (
    GRAM_BITS,
    gram_bits,
    integer_columns,
    integer_rows,
    solve_gram,
)

__all__ = ["LOG_ROUNDING", "RepresentedFit", "reported_mean"]

_LOGARITHM = Context(prec=60)
_EXPONENTIAL = Context(prec=30)
_LOG_PLACES = 40
# Averages of unit means that were rounded to 40 places can differ by more than the last one.
LOG_ROUNDING = Fraction(1, 10**38)
# The binary64 fit decides larger systems instead.
_GRAM_BITS = GRAM_BITS


def _rounded(value: Fraction, *, log_scale: bool) -> float:
    """Round an analysis-scale value once to the response scale."""
    if not log_scale:
        return float(value)
    exponent = _LOGARITHM.divide(Decimal(value.numerator), Decimal(value.denominator))
    return reported_exp(exponent, _EXPONENTIAL)


def reported_mean(units: Sequence[Sequence[float]], *, log_scale: bool) -> float:
    """Average the represented means in analysis units and round once for reporting."""
    values = ReadingMeans(units, log_scale=log_scale).represented
    return _rounded(sum(values, Fraction()) / len(values), log_scale=log_scale)


def _modeled(design: EffectsDesign) -> dict[int, int]:
    """Count the levels of each variable in the model. No other variable changes a fitted row."""
    modeled = sorted({variable for term in design.terms for variable in term})
    return {variable: len(design.variables[variable]) for variable in modeled}


class RepresentedFit:
    """The least-squares solution on the fitted binary64 rows, without rounding.

    Each estimate is a pair: the fit of the represented unit means, and the change of only
    those means to recorded decimals. Log estimates round to 40 decimal places.

    With ``zero_residuals``, the estimate at a tested row is the mean of its units.
    """

    def __init__(self, x: np.ndarray, means: ReadingMeans, *, zero_residuals: bool = False) -> None:
        self.x, self.means, self.log_scale = x, means, means.log_scale
        self.zero_residuals = zero_residuals
        self._unrounded: RepresentedFit | None = None
        self._levels: dict[tuple[EffectsDesign, int, bool], list[Fraction] | None] = {}

    @cached_property
    def _units(self) -> dict[tuple[float, ...], list[int]]:
        rows: dict[tuple[float, ...], list[int]] = {}
        for unit, row in enumerate(map(tuple, self.x.tolist())):
            rows.setdefault(row, []).append(unit)
        return rows

    @cached_property
    def _solution(self) -> tuple[np.ndarray, int] | None:
        """Return numerators for each kind of unit mean in columns, and their denominator."""
        rows = self._units
        x, widths = integer_columns(np.array(list(rows)))
        if gram_bits(x, len(self.x)) > _GRAM_BITS:
            return None
        counts = np.array(list(map(len, rows.values())), dtype=object)
        totals = [
            [sum((values[i] for i in units), Fraction()) for units in rows.values()]
            for values in (self.means.represented, self.means.resolved)
        ]
        scale = math.lcm(*(total.denominator for kind in totals for total in kind))
        y = np.array([[int(total * scale) for total in kind] for kind in totals], dtype=object).T
        solved = solve_gram((x.T * counts) @ x, x.T @ y)
        assert solved is not None
        numerators, determinant = solved
        return numerators * widths[:, None], determinant * scale

    @property
    def solved(self) -> bool:
        """Whether the integer system is small enough to solve."""
        return self._solution is not None

    def _estimate(self, numerator: int | Fraction, denominator: int) -> Fraction:
        value = Fraction(numerator) / denominator
        # Drop the guard digits of logarithms so that equal geometric means compare equal.
        return round(value, _LOG_PLACES) if self.log_scale else value

    def estimates(self, row: Sequence[Fraction]) -> tuple[Fraction, Fraction]:
        """Return a row's represented and recorded estimates on the analysis scale."""
        units = self._units.get(tuple(row)) if self.zero_residuals else None
        return self._project(row) if units is None else self._setting_mean(units)

    def _setting_mean(self, units: list[int]) -> tuple[Fraction, Fraction]:
        represented, recorded = (
            self._estimate(sum((kind[i] for i in units), Fraction()), len(units))
            for kind in (self.means.represented, self.means.resolved)
        )
        return represented, recorded

    def _project(self, row: Sequence[Fraction]) -> tuple[Fraction, Fraction]:
        assert self._solution is not None
        numerators, denominator = self._solution
        scale = math.lcm(*(value.denominator for value in row))
        weights = np.array([int(value * scale) for value in row], dtype=object)
        represented, recorded = weights @ numerators
        return self._estimate(represented, denominator * scale), self._estimate(
            recorded, denominator * scale
        )

    def tested_marginal(
        self, design: EffectsDesign, fixed: Mapping[int, Level | float], *, tested: bool = False
    ) -> tuple[Fraction, Fraction] | None:
        """Average the settings' means if that gives the fitted mean, or return nothing.

        Use one estimator on both sides of a contrast, even in an incomplete crossing. Pass
        ``tested`` for a mean that depends only on split-plot strata without error.
        """
        modeled = _modeled(design)
        free = [v for v in modeled if v not in fixed]
        one = len(free) == len(modeled) - 1
        if free and one and math.prod(modeled.values()) > len(self._units):
            return None
        if tested or self.zero_residuals or self._averages_settings(design, fixed):
            levels = [design.variables[i] for i in free]
            count = math.prod(map(len, levels))
            if count <= len(self._units):
                represented = recorded = Fraction()
                for values in product(*levels):
                    row = design.exact_row({**fixed, **dict(zip(free, values, strict=True))})
                    units = self._units.get(tuple(row))
                    if units is None:
                        break
                    a, b = self._setting_mean(units)
                    represented += a
                    recorded += b
                else:
                    return self._estimate(represented, count), self._estimate(recorded, count)
        return None

    def _averages_settings(self, design: EffectsDesign, fixed: Mapping[int, Level | float]) -> bool:
        """Whether the projection keeps the average reading at some fixed levels.

        A model with one column per setting fits every setting's mean. In a complete crossing
        with equal replication, any other model keeps the total of the readings that an
        indicator in its column space selects.
        """
        return len(self._units) == self.x.shape[1] or self.keeps_totals(design, fixed)

    def keeps_totals(self, design: EffectsDesign, fixed: Collection[int]) -> bool:
        """Whether the fit keeps the total at each level of these variables by balance alone."""
        modeled = _modeled(design)
        held = tuple(v for v in modeled if v in fixed)
        return (
            len(set(map(len, self._units.values()))) == 1
            and len(self._units) == math.prod(modeled.values())
            and (not held or held in design.terms)
            and all(v not in design.codes or modeled[v] == 2 for v in held)
        )

    def marginal(
        self, design: EffectsDesign, fixed: Mapping[int, Level | float], *, tested: bool = False
    ) -> tuple[Fraction, Fraction] | None:
        """Use the fitted projection for incomplete crossings, even at a tested midpoint.

        Return nothing if the mean needs a solution of a system that is too large.
        """
        if tested or self.zero_residuals or not self.solved:
            mean = self.tested_marginal(design, fixed, tested=tested)
            if mean is not None or not self.solved:
                return mean
        return self._project(design.exact_row(fixed))

    def unrounded_marginal(
        self, design: EffectsDesign, fixed: Mapping[int, Level], *, tested: bool = False
    ) -> tuple[Fraction, Fraction]:
        """Return a mean of planned levels on their unrounded codes.

        Means that are equal here in either part differ in the fit only by rounding.
        """
        exact, unrounded = self._on_integer_codes(design), design.unrounded
        if exact is None or unrounded is None:
            exact, unrounded = self, design
        pair = exact.marginal(unrounded, fixed, tested=tested)
        assert pair is not None
        return pair

    def _on_integer_codes(self, design: EffectsDesign) -> "RepresentedFit | None":
        """Return the fit on integer codes when rounding matters and the solve fits the budget."""
        unrounded = design.unrounded
        if unrounded is None:
            return None
        if self._unrounded is None:
            rows = [unrounded.exact_row(design.fitted_levels(r)) for r in self.x.tolist()]
            self._unrounded = RepresentedFit(
                np.array(rows, dtype=object), self.means, zero_residuals=self.zero_residuals
            )
        return self._unrounded if self._unrounded.solved else None

    @cached_property
    def coefficients(self) -> list[Fraction]:
        """The represented estimates of the model columns."""
        columns = np.eye(self.x.shape[1], dtype=int).tolist()
        return [self._project(list(map(Fraction, column)))[0] for column in columns]

    def level_means(
        self, design: EffectsDesign, variable: int, *, tested: bool = False
    ) -> list[Fraction] | None:
        """Return the means of a variable's levels, or nothing if they need too large a solution."""
        key = design, variable, tested
        if key not in self._levels:
            pairs = [
                self.marginal(design, {variable: level}, tested=tested)
                for level in design.variables[variable]
            ]
            means = [pair[0] for pair in pairs if pair is not None]
            self._levels[key] = means if len(means) == len(pairs) else None
        return self._levels[key]

    def can_tie(self, represented: Fraction, recorded: Fraction) -> bool:
        """Whether a mean is close enough to its recorded value for that value to prove a tie.

        Allow a one-step difference for a recorded tie. Where readings cancel, compare
        the change with the smallest one that a recorded reading can cause. Replication affects
        neither of them.
        """
        binary, decimal = self.rounded(represented), self.rounded(recorded)
        return (
            math.nextafter(binary, decimal) == decimal
            or abs(recorded - represented) <= self._negligible
        )

    @cached_property
    def _negligible(self) -> Fraction:
        values = sorted(set(self.means.resolved))
        gaps = (b - a for a, b in pairwise(values) if not self.equal(a, b))
        return Fraction(RECHECK) * min(gaps, default=Fraction()) / len(self._units)

    def equal(self, a: Fraction, b: Fraction) -> bool:
        """Whether two means are equal, up to the rounding of unit means on the log scale."""
        return abs(a - b) <= LOG_ROUNDING if self.log_scale else a == b

    def interval_center(
        self,
        design: EffectsDesign,
        fixed: Mapping[int, Level],
        pair: tuple[Fraction, Fraction],
        width: float,
    ) -> Fraction:
        """Return the center of a mean's interval with this half-width.

        It is zero if only rounding separates the mean from zero and the interval hides the change.
        """
        if width and abs(pair[0]) <= RECHECK * width:
            means = (*pair, *self.unrounded_marginal(design, fixed)) if self.solved else pair
            if any(self.equal(mean, Fraction()) for mean in means):
                return Fraction()
        return pair[0]

    def reported_marginal(
        self, design: EffectsDesign, fixed: Mapping[int, Level | float]
    ) -> float | None:
        """Round a fitted mean unless the required solution exceeds the work limit."""
        pair = self.marginal(design, fixed)
        return None if pair is None else self.rounded(pair[0])

    def rounded(self, estimate: Fraction) -> float:
        """Round an estimate once to the response scale."""
        return _rounded(estimate, log_scale=self.log_scale)

    def covers(self, row: Sequence[float]) -> bool:
        """Whether a fit without residual variance has an exact mean at this row."""
        return self.solved or tuple(row) in self._units

    def reported(self, row: Sequence[float]) -> float:
        """Round the represented mean of a tested or interpolated row."""
        return self.rounded(self.estimates([Fraction(value) for value in row])[0])

    @cached_property
    def _tested(self) -> tuple[np.ndarray, np.ndarray]:
        return np.array(list(self._units)), np.array([self.reported(row) for row in self._units])

    def enclosure(self, bounds: np.ndarray) -> tuple[float, float]:
        """Enclose the represented mean between closed binary64 model-row bounds."""
        assert self._solution is not None
        numerators, denominator = self._solution
        ends, scale = integer_rows(bounds)
        products = numerators[:, :1] * ends
        low, high = (
            self.rounded(self._estimate(extreme.sum(), denominator * scale))
            for extreme in (products.min(axis=1), products.max(axis=1))
        )
        return self.enclose_tested(bounds, (low, high))

    def enclose_tested(
        self, bounds: np.ndarray, fitted: tuple[float, float]
    ) -> tuple[float, float]:
        """Extend an enclosure of fitted means to every tested setting between the bounds."""
        rows, means = self._tested
        tested = means[np.all((bounds[:, 0] <= rows) & (rows <= bounds[:, 1]), axis=1)]
        return float(tested.min(initial=fitted[0])), float(tested.max(initial=fitted[1]))
