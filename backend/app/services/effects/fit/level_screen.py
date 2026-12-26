"""Prove which decisions of a fit with residual variance cannot depend on rounded levels."""

import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

import numpy as np
from scipy import stats

from app.schemas.study_effects import EffectAdjustment
from app.services.effects.fit.comparison_integration import bonferroni_upper
from app.services.effects.fit.contrasts import Effect
from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.margins import Margin, variable_margin
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.refinement import ROUNDING, vector_norm
from app.services.effects.fit.term_precision import RECHECK
from app.services.effects.fit.term_tests import TermTest

__all__ = ["LevelScreen", "ReportedComparisons", "critical_shift", "reported_comparisons"]

# Two rounded codes and their rounded product are within 2⁻⁵¹ of the largest entry of their
# column. The factor of two covers the rounding of the inverse factor.
_ENTRY_ROUNDING = 2.0**-50
_CALLS = {"best": 1, "could_be_best": 0, "not_best": -1}


@dataclass(frozen=True, slots=True)
class ReportedComparisons:
    """The reported comparisons of one block or factor, by level position.

    Attributes:
        pairs: Each comparison's level and reference.
        directions: The sign of each detected change, or zero without a detection. Against
            the best level it is 1 for best and -1 for not best.
        with_best: Whether every level is compared with the best of the others.
        criticals: With residual variance, one value for each comparison, or for each level
            if ``with_best``.
    """

    variable: int
    pairs: list[tuple[int, int]]
    directions: list[int]
    with_best: bool
    minimize: bool
    adjustments: list[EffectAdjustment]
    criticals: list[float]

    @property
    def families(self) -> dict[int, list[int]]:
        """Map each control level to the positions of its critical value.

        Only Dunnett and Hsu critical values depend on the correlations of the contrasts.
        """
        found: dict[int, list[int]] = {}
        for index, (pair, adjustment) in enumerate(zip(self.pairs, self.adjustments, strict=True)):
            if adjustment in ("dunnett", "hsu"):
                found.setdefault(pair[0 if self.with_best else 1], []).append(index)
        return found


def reported_comparisons(
    design: EffectsDesign, effects: Sequence[Effect]
) -> dict[int, ReportedComparisons]:
    """Use the critical values and analysis-scale directions from the reported comparisons."""
    found = {}
    for variable, names in enumerate(design.variables):
        own = [effect for effect in effects if effect.factor == design.factor(variable)]
        levels = {level: i for i, level in enumerate(names)}
        with_best = any(effect.best_call is not None for effect in own)
        if with_best:
            # Hsu's criticals are indexed by level. The presentation puts the winner first.
            own.sort(key=lambda effect: levels[effect.level])
        directions = []
        for effect in own:
            if effect.best_call is not None:
                directions.append(_CALLS[effect.best_call])
            elif effect.resolved:
                directions.append(1 if effect.analysis_estimate > 0 else -1)
            else:
                directions.append(0)
        found[variable] = ReportedComparisons(
            variable,
            [(levels[effect.level], levels[effect.reference]) for effect in own],
            directions,
            with_best,
            with_best and own[0].minimize,
            [effect.adjustment for effect in own],
            [effect.critical for effect in own],
        )
    return found


def critical_shift(
    mass: float, critical: float, contrasts: int, df: int, level: float, *, one_sided: bool
) -> float:
    """Bound the change of a maximum-t critical value if its tail probability changes by ``mass``.

    The contrasts stay within a cutoff c on c times a fixed convex set. Their probability P(c)
    on a multivariate t distribution then makes P^(-1/df) convex in c (Borell 1975, "Convex set
    functions in d-space", Periodica Mathematica Hungarica 6). Bonferroni's inequality gives a
    cutoff with half the tail, and the chord to it bounds the slope of P at the critical value.
    """
    if mass >= level / 2 or level >= 0.5:
        return math.inf
    room = bonferroni_upper(contrasts, df, level / 2, one_sided) - critical
    curvature = ((1 - level / 2) / (1 - level - mass)) ** (1 + 1 / df)
    return 2 * mass / level * room * curvature


class LevelScreen:
    """Bound how far rounded levels can move each statistic of a fit with residual variance.

    Let X hold the stored rows and X + E the entered rows in the same units. If ‖Ev‖ ≤ η‖Xv‖
    for every v, the projections on any subset of the columns differ by at most η in norm
    (Stewart 1977, https://doi.org/10.1137/1019104). An intercept removes the mean of the
    readings, so no fitted length moves by more than η times the centered response norm.
    """

    def __init__(self, design: EffectsDesign, fit: EffectsOLS) -> None:
        self.design, self.fit = design, fit
        sizes = [0.0]
        for index, term in enumerate(design.terms):
            numeric = [design.codes[v] for v in term if v in design.codes]
            size = math.prod(max(map(abs, codes.values())) for codes in numeric) if numeric else 0.0
            sizes += [size] * len(design.columns(index))
        self.spread = vector_norm(fit.y - fit.y.mean())
        # Entries of a row of E R⁻¹, and so of the change in a marginal mean's row times R⁻¹.
        self.shift = _ENTRY_ROUNDING * vector_norm(np.array(sizes) @ np.abs(fit.r_inv))
        self.turn = math.sqrt(len(fit.y)) * self.shift

    def _apart(self, size: float, critical: float, shift: float = 0.0, drift: float = 0.0) -> bool:
        """Whether a standardized length stays on its side of the critical value.

        A term's length moves by at most 2η. For a contrast, the perturbation bound of the
        pseudoinverse gives 4η + 3γ, where γ is the relative change of its row. The critical
        value itself moves by at most ``drift``.
        """
        cut = critical * self.fit.sd
        reach = (4 + (critical + drift) / math.sqrt(self.fit.df)) * self.turn + ROUNDING + shift
        allowance = reach * self.spread + RECHECK * cut + drift * self.fit.sd
        return self.turn <= 0.25 and abs(size - cut) > allowance

    def coefficient_shift(self, columns: list[int]) -> float:
        """Bound the sum of the changes of some coefficients, with the rounding of the fit.

        The row of a coefficient does not change, so the pseudoinverse bound is 4η.
        """
        if self.turn > 0.25:
            return math.inf
        lengths = np.hypot.reduce(self.fit.r_inv[columns], axis=1)
        return (4 * self.turn + ROUNDING) * self.spread * math.fsum(lengths.tolist())

    def keeps_residual(self, floor: float, *, replicated: bool) -> bool:
        """Whether the residual stays above the response floor on the entered levels.

        Established replicate variation is a residual at any levels.
        """
        if replicated:
            return True
        means = self.fit.means
        change = None if means is None else means.conversion
        recorded = 0.0 if change is None else 2 * vector_norm(change)
        residual = self.fit.sd * math.sqrt(self.fit.df)
        moved = (self.turn + ROUNDING) * self.spread
        return self.turn <= 0.25 and residual > floor + moved + recorded

    def keeps_tests(self, terms: Sequence[TermTest]) -> bool:
        """Whether every Type II test gives the same decision on the entered levels.

        A subnormal sum of squares has too few digits to compare with its cutoff.
        """
        level, df = self.fit.test_level, self.fit.df
        return all(
            not 0 < test.sum_of_squares < sys.float_info.min
            and self._apart(
                math.sqrt(test.sum_of_squares),
                math.sqrt(test.numerator_df * stats.f.isf(level, test.numerator_df, df)),
            )
            for test in terms
        )

    def _drifts(self, comparisons: ReportedComparisons, margin: Margin) -> list[float] | None:
        """Bound how far each critical value moves, or return nothing if a contrast has no error.

        The unit vector of a contrast moves by at most 4η + 3γ, so its angle moves by at most
        π/2 times that. An angle φ between two t statistics separates them at a cutoff with a
        probability of at most φ/π. The sum over the contrasts bounds the change of the tail.
        """
        drifts = [0.0] * len(comparisons.criticals)
        for control, members in comparisons.families.items():
            others = [level for level in range(len(margin.rows)) if level != control]
            sizes = [margin.standard_error(level, control) / self.fit.sd for level in others]
            if not all(sizes):
                return None
            mass = sum(4 * self.turn + 6 * self.shift / size for size in sizes) / 2
            drift = critical_shift(
                mass,
                comparisons.criticals[members[0]],
                len(others),
                self.fit.df,
                self.fit.test_level,
                one_sided=comparisons.with_best,
            )
            for index in members:
                drifts[index] = drift
        return drifts

    def keeps_comparisons(self, comparisons: ReportedComparisons) -> bool:
        """Whether every comparison of one variable gives the same decision."""
        margin = variable_margin(self.design, self.fit, self.fit, comparisons.variable)
        drifts = self._drifts(comparisons, margin)
        if drifts is None:
            return False
        cutoffs = list(zip(comparisons.criticals, drifts, strict=True))
        if comparisons.with_best:
            pairs = [
                (i, j, cutoff)
                for i, j in combinations(range(len(cutoffs)), 2)
                for cutoff in (cutoffs[i], cutoffs[j])
            ]
        else:
            pairs = [(*pair, c) for pair, c in zip(comparisons.pairs, cutoffs, strict=True)]
        for level, reference, (critical, drift) in pairs:
            estimate, error = margin.contrast(level, reference)
            size = error / self.fit.sd
            if not size or not self._apart(
                abs(estimate) / size, critical, 6 * self.shift / size, drift
            ):
                return False
        return True
