"""Balanced split-plot design validation and stratum-specific least squares."""

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property

import numpy as np
from scipy import stats

from app.core.study_levels import FactorStratum
from app.services.effects.fit.design import EffectsDesign, Level, binary_weights
from app.services.effects.fit.matrix import Refusal, RefusalReason
from app.services.effects.fit.measurements import StratumMeans, UnitMeans
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.recorded import RepresentedFit


@dataclass(frozen=True, slots=True)
class SplitPlot:
    """A rectangular allocation of model rows to whole plots."""

    rows: np.ndarray
    whole_factors: frozenset[str]
    whole_df: int
    sub_df: int

    @classmethod
    def validate(
        cls,
        design: EffectsDesign,
        strata: Mapping[str, FactorStratum],
        labels: Sequence[str | None],
        levels: Sequence[tuple[str, ...]],
        unit_ids: Sequence[str],
    ) -> "SplitPlot | Refusal":
        """Require equal whole-plot replication and the same complete subplot grid."""
        whole = [i for i, name in enumerate(design.factors) if strata.get(name) == "whole_plot"]
        sub = [i for i, name in enumerate(design.factors) if strata.get(name) == "sub_plot"]
        if not whole or not sub or len(whole) + len(sub) != len(design.factors):
            return Refusal(RefusalReason.SPLIT_PLOT_FACTOR_STRATA)
        if not labels:
            return Refusal(RefusalReason.SPLIT_PLOT_MISSING_UNIT)
        plots: dict[str, list[int]] = defaultdict(list)
        for i, label in enumerate(labels):
            if label is None:
                return Refusal(RefusalReason.SPLIT_PLOT_MISSING_UNIT, unit_id=unit_ids[i])
            plots[label].append(i)
        if design.blocked:
            return Refusal(RefusalReason.SPLIT_PLOT_WITH_BLOCKS)
        groups = list(plots.values())
        for group in groups:
            for i in whole:
                if any(levels[row][i] != levels[group[0]][i] for row in group):
                    return Refusal(
                        RefusalReason.SPLIT_PLOT_WHOLE_FACTOR_VARIES,
                        unit_id=unit_ids[group[0]],
                        factors=design.names((i,)),
                    )
        if len({len(group) for group in groups}) != 1:
            return Refusal(RefusalReason.SPLIT_PLOT_UNEQUAL_SIZE)
        subplot_cells = math.prod(len(design.levels[i]) for i in sub)
        for group in groups:
            counts = Counter(tuple(levels[row][i] for i in sub) for row in group)
            if len(counts) != subplot_cells:
                return Refusal(RefusalReason.SPLIT_PLOT_MISSING_UNIT, unit_id=unit_ids[group[0]])
            if len(set(counts.values())) != 1:
                return Refusal(RefusalReason.SPLIT_PLOT_UNBALANCED_TREATMENTS)
        whole_cells = Counter(tuple(levels[group[0]][i] for i in whole) for group in groups)
        if (
            len(whole_cells) != math.prod(len(design.levels[i]) for i in whole)
            or len(set(whole_cells.values())) != 1
        ):
            return Refusal(RefusalReason.SPLIT_PLOT_UNBALANCED_TREATMENTS)
        whole_columns = 1 + sum(
            len(design.columns(i)) for i, term in enumerate(design.terms) if set(term) <= set(whole)
        )
        whole_df = len(groups) - whole_columns
        sub_df = len(labels) - len(groups) - (design.ends[-1] - whole_columns)
        if min(whole_df, sub_df) <= 0:
            return Refusal(RefusalReason.SPLIT_PLOT_NO_ERROR_DF)
        return cls(np.array(groups), frozenset(design.names(whole)), whole_df, sub_df)

    def between[L](self, design: EffectsDesign, fixed: Mapping[int, L]) -> dict[int, L]:
        """Keep the levels of the whole-plot factors and average over the others."""
        return {v: level for v, level in fixed.items() if design.factor(v) in self.whole_factors}


class _StratumFits(RepresentedFit):
    """Estimate the two parts of a mean from the exact fits of their own strata.

    Rounded products of codes are not constant within plots. A joint solution would carry
    some of one stratum's error into a contrast that depends only on the other.
    """

    def __init__(
        self, means: UnitMeans, layout: SplitPlot, whole: RepresentedFit, sub: RepresentedFit
    ) -> None:
        zero = whole.zero_residuals and sub.zero_residuals
        super().__init__(whole.x, means, zero_residuals=zero)
        self._layout, self._whole, self._sub = layout, whole, sub

    @property
    def solved(self) -> bool:
        return self._whole.solved

    def _combined[L](
        self,
        design: EffectsDesign,
        fixed: Mapping[int, L],
        estimate: Callable[[RepresentedFit, Mapping[int, L]], tuple[Fraction, Fraction] | None],
    ) -> tuple[Fraction, Fraction] | None:
        """Add the part between plots to the part within them."""
        between = self._layout.between(design, fixed)
        mean = estimate(self._whole, between)
        if fixed == between or mean is None:
            return mean
        total, average = estimate(self._sub, fixed), estimate(self._sub, between)
        if total is None or average is None:
            return None
        return mean[0] + (total[0] - average[0]), mean[1] + (total[1] - average[1])

    def marginal(
        self, design: EffectsDesign, fixed: Mapping[int, Level | float], *, tested: bool = False
    ) -> tuple[Fraction, Fraction] | None:
        """Take the part from each stratum without error from the means at tested settings."""
        return self._combined(design, fixed, lambda fit, v: fit.marginal(design, v, tested=tested))

    def unrounded_marginal(
        self, design: EffectsDesign, fixed: Mapping[int, Level], *, tested: bool = False
    ) -> tuple[Fraction, Fraction]:
        pair = self._combined(
            design, fixed, lambda fit, v: fit.unrounded_marginal(design, v, tested=tested)
        )
        assert pair is not None
        return pair


class SplitPlotOLS(EffectsOLS):
    """Use orthogonal projections onto plot means and within-plot deviations."""

    def __init__(
        self,
        x: np.ndarray,
        y: np.ndarray,
        layout: SplitPlot,
        *,
        log_scale: bool,
        test_level: float,
        origin: float | None = None,
        means: UnitMeans | None = None,
    ) -> None:
        super().__init__(
            x, y, origin=origin, log_scale=log_scale, test_level=test_level, means=means
        )
        self.layout = layout
        rows = layout.rows
        weights = self.r_inv @ (x @ self.r_inv).T
        whole_weights = weights[:, rows].mean(axis=2)
        self.whole = self._stratum(
            whole_weights * math.sqrt(rows.shape[1]), layout.whole_df, whole=True
        )
        sub_weights = (weights[:, rows] - whole_weights[:, :, None]).reshape(x.shape[1], -1)
        self.sub = self._stratum(sub_weights, layout.sub_df, whole=False)
        self.residual_total, self.df, self.sd = self.sub.residual_total, self.sub.df, self.sub.sd

    def _stratum(self, weights: np.ndarray, df: int, *, whole: bool) -> EffectsOLS:
        # In a balanced crossing both projections preserve the model space. Project
        # the observations first so a noisy stratum cannot erase the other's error.
        means = StratumMeans(self.means, self.y, self.layout.rows, whole=whole)
        fit = EffectsOLS(
            self.x,
            means.centered,
            origin=means.origin,
            log_scale=self.log_scale,
            test_level=self.test_level,
            means=means,
            residual_df=df,
        )
        fit.r_inv = weights
        return fit

    @property
    def zero_variance(self) -> bool:
        return self.whole.sd == self.sub.sd == 0

    def contrast_fit(self, factor: str | None) -> EffectsOLS:
        """Use the variance and degrees of freedom for a factor's marginal contrasts."""
        return self.whole if factor in self.layout.whole_factors else self.sub

    @cached_property
    def represented(self) -> RepresentedFit | None:
        whole, sub = self.whole.represented, self.sub.represented
        if self.means is None or whole is None or sub is None:
            return None
        return _StratumFits(self.means, self.layout, whole, sub)

    def marginal_interval(
        self, design: EffectsDesign, fixed: Mapping[int, Level]
    ) -> tuple[float, float, float]:
        """Evaluate a mean of whole plots on its average row, not on rounded subplot codes.

        Without error in either stratum, a mean comes from its tested settings instead.
        """
        between, unrounded = self.layout.between(design, fixed), design.unrounded or design
        if self.sub.sd and unrounded.exact_row(fixed) == unrounded.exact_row(between):
            fixed = between
        return super().marginal_interval(design, fixed)

    def _marginal_parts(
        self, design: EffectsDesign, fixed: Mapping[int, Level]
    ) -> tuple[EffectsOLS, list[Fraction], float]:
        """Use Satterthwaite degrees of freedom when both strata contribute.

        Averaging a mean's row over every subplot factor gives the part that varies between
        whole plots. The rest varies only within them. Neither part has a covariance with
        the other stratum, so rounding must not give it one.
        """
        between = self.layout.between(design, fixed)
        average, exact = design.exact_row(between), design.exact_row(fixed)
        fit: EffectsOLS = self.whole
        row, sub_se = average, 0.0
        whole_se = self.whole.standard_error(binary_weights(average)[0])
        if fixed != between:
            within = [a - b for a, b in zip(exact, average, strict=True)]
            fit, row, sub_se = self, exact, self.sub.standard_error(binary_weights(within)[0])
        error = math.hypot(whole_se, sub_se)
        width = 0.0
        if error:
            df = 1 / ((whole_se / error) ** 4 / self.whole.df + (sub_se / error) ** 4 / self.sub.df)
            width = float(stats.t.isf(self.test_level / 2, df)) * error
        return fit, row, width
