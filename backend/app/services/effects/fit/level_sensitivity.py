"""Find decisions of an independent fit that depend on rounding the entered numeric levels."""

import copy
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from itertools import product
from typing import NamedTuple

import numpy as np

from app.services.effects.fit.contrasts import Effect
from app.services.effects.fit.design import EffectsDesign, Level, binary_weights
from app.services.effects.fit.level_replay import ExactRows, nested_residuals
from app.services.effects.fit.level_screen import (
    LevelScreen,
    ReportedComparisons,
    reported_comparisons,
)
from app.services.effects.fit.margins import Margin, _ranks
from app.services.effects.fit.measurements import UnitMeans, response_floor
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.recorded import LOG_ROUNDING, RepresentedFit
from app.services.effects.fit.refinement import ROUNDING, vector_norm
from app.services.effects.fit.term_precision import RECHECK, BoundaryTest
from app.services.effects.fit.term_tests import TermTest
from app.services.exact_design import adjugate, gram_bits

__all__ = ["EnteredFit", "LevelSensitivity", "entered_boundary", "level_sensitivity"]

_GRAM_BITS = 120_000
_SETTINGS = 256


class _EnteredDesign(EffectsDesign):
    """The fitted model on integer codes that keep the entered levels exact.

    Attributes:
        widths: The constant that multiplies each column of the entered model.
    """

    def __init__(self, design: EffectsDesign) -> None:
        self.__dict__.update(vars(design))
        scales, self.codes = design.integer_coding
        self._averages = {}
        self.unrounded = None
        self.widths = [1]
        for index, term in enumerate(design.terms):
            width = math.prod(scales.get(variable, 1) for variable in term)
            self.widths += [width] * len(design.columns(index))

    def _term_average(
        self, term: tuple[int, ...], fixed: Mapping[int, Level | float]
    ) -> list[Fraction]:
        # Integer products are exact, so interaction averages factor over independent axes.
        if len(term) == 1 or term[0] == term[1]:
            return super()._term_average(term, fixed)
        bases = [self.basis(v, fixed) if v in fixed else self._term_average((v,), {}) for v in term]
        return [Fraction(math.prod(values)) for values in product(*bases)]


def _affordable(engine: BoundaryTest) -> bool:
    rows = engine.rows
    return (
        rows.shape[1] * max(abs(rows).flat).bit_length() <= 4096
        and gram_bits(rows, len(engine.values)) <= _GRAM_BITS
    )


def _entered_rows(entered: _EnteredDesign, cells: Sequence[tuple[Level, ...]]) -> np.ndarray | None:
    """Return one row per unit, or nothing beyond the limit on distinct settings.

    Distinct levels can share a stored code. The scaled integers stay Fractions so that NumPy
    cannot promote a mix of signed and unsigned coordinates to binary64.
    """
    rows: dict[tuple[Level, ...], list[Fraction]] = {}
    for cell in cells:
        if cell not in rows:
            if len(rows) == _SETTINGS:
                return None
            rows[cell] = entered.exact_row(dict(enumerate(cell)))
    return np.array([rows[cell] for cell in cells], dtype=object)


def entered_boundary(x: np.ndarray, means: UnitMeans, df: int) -> BoundaryTest | None:
    """Solve the fit on exact rows, one per unit in the order of the means.

    Return nothing beyond the work limits, or if the rows lose rank without rounding.
    """
    engine = BoundaryTest(x, means.centered, means, df)
    if not engine.solvable or not _affordable(engine):
        return None
    inverse = adjugate((engine.rows.T * engine.counts) @ engine.rows)
    if inverse is None:
        return None
    engine.inverse = inverse
    return engine if engine.residual is not None else None


class EnteredSolution(NamedTuple):
    """The exact fit on the entered levels."""

    design: _EnteredDesign
    rows: np.ndarray
    boundary: BoundaryTest


@dataclass(frozen=True)
class EnteredFit:
    """A fit whose entered levels are solved at most once, for every check that needs them.

    Attributes:
        cells: The cells of the units in the fit.
    """

    design: EffectsDesign
    cells: Sequence[tuple[Level, ...]]
    fit: EffectsOLS

    @cached_property
    def screen(self) -> LevelScreen:
        return LevelScreen(self.design, self.fit)

    @cached_property
    def solution(self) -> EnteredSolution | None:
        """Solve the entered rows if they and the stored rows are within the work limits."""
        fit = self.fit
        if fit.means is None or fit.x.shape[1] > 32 or not _affordable(fit.boundary):
            return None
        design = _EnteredDesign(self.design)
        rows = _entered_rows(design, self.cells)
        if rows is None or fit.boundary.residual is None:
            return None
        boundary = entered_boundary(rows, fit.means, fit.df)
        return None if boundary is None else EnteredSolution(design, rows, boundary)


def _detected(
    engine: BoundaryTest, design: EffectsDesign, index: int, floor: float, *, log_scale: bool
) -> bool:
    """Test the exact Type II projection, including effects hidden by omitted interactions."""
    augmented, reduced = nested_residuals(engine, design, index)
    sums = [a - b for a, b in zip(reduced, augmented, strict=True)]
    least = (Fraction(floor) * engine.scale) ** 2
    radii = [Fraction(ROUNDING) ** 2 * value for value in reduced]
    if all(ss > max(least, r) for ss, r in zip(sums, radii, strict=True)):
        return True
    if radii[0] <= least or engine.rounded or not all(sums):
        return False
    if log_scale:
        cutoff = float(LOG_ROUNDING) * math.sqrt(len(engine.values))
        least = max(least, (Fraction(cutoff) * engine.scale) ** 2)
    return sums[0] > least


@dataclass(frozen=True, slots=True, kw_only=True)
class _ExactMargin(Margin):
    """Check numerical ties on either set of rows in the fitted units."""

    scaled: np.ndarray
    floor: float

    def _sensitivity(self, contrast: np.ndarray) -> float:
        # A pair of distinct entered levels can share one binary64 code. Apply the
        # inverse on the same scaled columns as the subtraction, before rounding.
        adj, determinant = self.fit.boundary.inverse
        return math.fsum(
            math.sqrt(v * v * a / determinant)
            for v, a in zip(contrast, adj.diagonal(), strict=True)
            if v
        )

    def near(self, fit: EffectsOLS, level: int, reference: int, gap: float) -> bool:
        engine = fit.boundary
        adj, determinant = engine.inverse
        contrast = self.scaled[level] - self.scaled[reference]
        size = float(abs(fit.y).max()) * self._sensitivity(contrast)
        weights = np.array((engine.rows @ (adj @ contrast)) / determinant, dtype=float)
        spacing = np.spacing(1.0 if fit.log_scale else abs(fit.y + fit.origin))
        recording = float(np.sum(abs(weights[engine.setting]) * spacing))
        return abs(gap) <= RECHECK * size + 4 * recording

    def rounds_to_zero(self, change: Fraction, level: int, reference: int) -> bool:
        engine = self.fit.boundary
        beta, determinant = engine.full
        contrast = self.scaled[level] - self.scaled[reference]
        threshold = Fraction(self.floor * self._sensitivity(contrast))
        scale = determinant * engine.scale
        changes = contrast @ beta
        return any(abs(value) <= threshold * scale for value in changes)


def _level_decisions(
    design: EffectsDesign, fit: EffectsOLS, variable: int, floor: float
) -> tuple[list[int], bool | None] | None:
    """Return the order and, where balance lets the contrasts decide it, the term decision."""
    exact = fit.exact
    if exact is None:
        return None
    try:
        means = exact.level_means(design, variable, tested=True)
    except OverflowError:
        # An entered log mean can exceed the reporting range even when the stored mean fits.
        return None
    if means is None:
        return None
    rows = [design.exact_row({variable: level}) for level in design.variables[variable]]
    scaled = np.array(rows, dtype=object) * fit.boundary.widths
    if isinstance(design, _EnteredDesign):
        rows = [[v / w for v, w in zip(row, design.widths, strict=True)] for row in rows]
    weights = [binary_weights(row) for row in rows]
    high, low = (np.array(part) for part in zip(*weights, strict=True))
    margin = _ExactMargin(fit, high, low, scaled=scaled, floor=floor)
    ranks = _ranks(design, fit, margin, variable, exact, means, refined=False)
    between = None
    if exact.keeps_totals(design, (variable,)):
        between = any(ranks) and len(set(means)) > 1
    return ranks, between


def _sign(value: int) -> int:
    return (value > 0) - (value < 0)


@dataclass(frozen=True, slots=True)
class _Errorless:
    """The decisions on one set of rows that fit the readings without error."""

    design: EffectsDesign
    fit: EffectsOLS
    floor: float

    def detects(self, index: int) -> bool:
        log_scale = self.fit.log_scale
        return _detected(self.fit.boundary, self.design, index, self.floor, log_scale=log_scale)

    def levels(self, variable: int) -> tuple[Sequence[int], bool | None] | None:
        return _level_decisions(self.design, self.fit, variable, self.floor)

    def directions(
        self, comparisons: ReportedComparisons, ranks: Sequence[int], best: int
    ) -> list[int | None]:
        if not comparisons.with_best:
            return [_sign(ranks[a] - ranks[b]) for a, b in comparisons.pairs]
        lead = [best * rank for rank in ranks]
        return [
            _sign(lead[a] - max(other for i, other in enumerate(lead) if i != a))
            for a, _ in comparisons.pairs
        ]


def _changed_comparison(
    reported: Sequence[int], stored: Sequence[int | None], entered: Sequence[int | None]
) -> bool:
    return any(
        after is not None and before != after and before == call
        for call, before, after in zip(reported, stored, entered, strict=True)
    )


class LevelSensitivity(NamedTuple):
    """How an independent fit depends on rounding its entered numeric levels.

    Attributes:
        terms: The terms whose reported test or comparison changes on the entered levels.
            Names match ``TermTest.factors``. A comparison counts under its main term.
        residual: Whether the reported residual variance comes only from rounded levels.
            ``None`` if no variance is reported or the check could not decide.
        checked: Whether the check settled every reported test and comparison. If not, a
            term that is not named can still depend on rounding.
    """

    terms: tuple[tuple[str, ...], ...]
    residual: bool | None
    checked: bool


def level_sensitivity(
    entered: EnteredFit, terms: Sequence[TermTest], effects: Sequence[Effect]
) -> LevelSensitivity:
    """Compare the reported decisions with the same decisions on unrounded levels.

    Nothing is checked for a split-plot fit, or for a fit whose residual variance is zero as
    reported but not on the entered levels.
    """
    design, fit = entered.design, entered.fit
    means = fit.means
    if means is None or any(test.error_stratum is not None for test in terms):
        return LevelSensitivity((), None, False)
    noisy = fit.sd > 0
    if not design.has_rounded_terms:
        return LevelSensitivity((), False if noisy else None, True)
    floor = response_floor(fit.x, fit.y, vector_norm(fit.y - fit.y.mean()), means.spacing)
    replicated = fit._response_rounding.variation
    comparisons = reported_comparisons(design, effects)
    residual = None
    if noisy:
        screen = entered.screen
        if screen.keeps_residual(floor, replicated=replicated):
            residual = False
            if screen.keeps_tests(terms) and all(
                map(screen.keeps_comparisons, comparisons.values())
            ):
                return LevelSensitivity((), False, True)
    unsettled = LevelSensitivity((), residual, False)
    if entered.solution is None:
        return unsettled
    revised, x, engine = entered.solution
    stored = fit.boundary
    assert stored.residual is not None and engine.residual is not None
    least = (Fraction(floor) * stored.scale) ** 2
    exact = not replicated and min(engine.residual) <= least
    before: _Errorless | ExactRows
    if noisy:
        if not replicated and min(stored.residual) <= least:
            # The levels cannot explain a residual that the stored rows do not have.
            return unsettled
        before = ExactRows(design, stored, fit.test_level)
    elif exact and fit.exact is not None:
        before = _Errorless(design, fit, floor)
    else:
        return unsettled
    reported = before if isinstance(before, ExactRows) else None
    after: _Errorless | ExactRows = ExactRows(revised, engine, fit.test_level, reported)
    if exact:
        probe = copy.copy(fit)
        probe.boundary = engine
        probe.represented = RepresentedFit(x, means, zero_residuals=True)
        probe.residual_total = probe.sd = 0.0
        after = _Errorless(revised, probe, floor)
    try:
        found, checked = _changed_terms(design, terms, comparisons, before, after)
    except OverflowError:
        # An entered sum of squares can exceed the reporting range even when the stored one fits.
        found, checked = [], False
    return LevelSensitivity(tuple(found), exact if noisy else None, checked)


def _changed_terms(
    design: EffectsDesign,
    terms: Sequence[TermTest],
    comparisons: dict[int, ReportedComparisons],
    stored: _Errorless | ExactRows,
    entered: _Errorless | ExactRows,
) -> tuple[list[tuple[str, ...]], bool]:
    """Name each changed term once, and tell whether every comparison could be repeated."""
    found, checked = [], True
    for index, (term, test) in enumerate(zip(design.terms, terms, strict=True)):
        before = after = None
        changed = False
        if len(term) == 1:
            reported = comparisons[term[0]]
            original, revised = stored.levels(term[0]), entered.levels(term[0])
            if original is None or revised is None:
                checked = False
            else:
                means, before = original
                moved, after = revised
                best = -1 if reported.minimize else 1
                original_calls = stored.directions(reported, means, best)
                calls = entered.directions(reported, moved, best)
                checked = checked and original_calls == reported.directions and None not in calls
                changed = _changed_comparison(reported.directions, original_calls, calls)
        # A warning for one comparison does not settle the other comparisons or the term.
        if before is None:
            before = stored.detects(index)
        if after is None:
            after = entered.detects(index)
        checked = checked and before == test.resolved
        if changed or (before == test.resolved and before != after):
            found.append(test.factors)
    return found, checked
