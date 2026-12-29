"""Balanced split-plot design validation and stratum-specific least squares."""

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy import stats

from app.core.study_levels import FactorStratum
from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.matrix import Refusal, RefusalReason
from app.services.effects.fit.measurements import response_origin
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.tolerances import SUPPORT_TOLERANCE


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
        if len({len(g) for g in groups}) != 1:
            return Refusal(RefusalReason.SPLIT_PLOT_UNEQUAL_SIZE)
        subplot_cells = math.prod(len(design.levels[i]) for i in sub)
        for group in groups:
            counts = Counter(tuple(levels[row][i] for i in sub) for row in group)
            if len(counts) != subplot_cells:
                return Refusal(RefusalReason.SPLIT_PLOT_MISSING_UNIT, unit_id=unit_ids[group[0]])
            if len(set(counts.values())) != 1:
                return Refusal(RefusalReason.SPLIT_PLOT_UNBALANCED_TREATMENTS)
        whole_cells = Counter(tuple(levels[g[0]][i] for i in whole) for g in groups)
        if (
            len(whole_cells) != math.prod(len(design.levels[i]) for i in whole)
            or len(set(whole_cells.values())) != 1
        ):
            return Refusal(RefusalReason.SPLIT_PLOT_UNBALANCED_TREATMENTS)
        whole_cols = 1 + sum(
            len(design.columns(i)) for i, t in enumerate(design.terms) if set(t) <= set(whole)
        )
        whole_df, sub_df = (
            len(groups) - whole_cols,
            len(labels) - len(groups) - (design.ends[-1] - whole_cols),
        )
        if min(whole_df, sub_df) <= 0:
            return Refusal(RefusalReason.SPLIT_PLOT_NO_ERROR_DF)
        return cls(np.array(groups), frozenset(design.names(whole)), whole_df, sub_df)

    def between[L](self, design: EffectsDesign, fixed: Mapping[int, L]) -> dict[int, L]:
        """Keep the levels of the whole-plot factors and average over the others."""
        return {v: level for v, level in fixed.items() if design.factor(v) in self.whole_factors}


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
        spread: float | None = None,
    ) -> None:
        super().__init__(
            x, y, origin=origin, spread=spread, log_scale=log_scale, test_level=test_level
        )
        self.layout = layout
        rows = layout.rows
        weights = self.r_inv @ (self.x @ self.r_inv).T
        whole_weights = weights[:, rows].mean(axis=2)
        self.whole = self._stratum(
            whole_weights * math.sqrt(rows.shape[1]), layout.whole_df, whole=True
        )
        sub_weights = (weights[:, rows] - whole_weights[:, :, None]).reshape(self.x.shape[1], -1)
        self.sub = self._stratum(sub_weights, layout.sub_df, whole=False)
        self.rss, self.df, self.sd = self.sub.rss, self.sub.df, self.sub.sd
        self.zero_variance = self.sub.zero_variance

    def _stratum(self, weights: np.ndarray, df: int, *, whole: bool) -> EffectsOLS:
        projected = np.empty_like(self.y)
        for group in self.layout.rows.tolist():
            mean = math.fsum(self.y[i] for i in group) / len(group)
            projected[group] = mean if whole else self.y[group] - mean
        stratum_origin = response_origin(projected)
        fit = EffectsOLS(
            self.x,
            projected - stratum_origin,
            origin=self.origin + stratum_origin if whole else stratum_origin,
            spread=self.spread,
            log_scale=self.log_scale,
            test_level=self.test_level,
            residual_df=df,
        )
        fit.r_inv = weights
        return fit

    @property
    def any_zero_variance(self) -> bool:
        """Whether either error stratum has no measurable residual variation."""
        return self.whole.zero_variance or self.sub.zero_variance

    def contrast_fit(self, factor: str | None) -> EffectsOLS:
        """Use the variance and degrees of freedom for a factor's marginal contrasts."""
        return self.whole if factor in self.layout.whole_factors else self.sub

    def marginal_interval(
        self, design: EffectsDesign, fixed: Mapping[int, Level]
    ) -> tuple[float, float | None, float | None]:
        """Use Satterthwaite degrees of freedom when both strata contribute."""
        between = self.layout.between(design, fixed)
        average = design.row(between)
        row = design.row(fixed)
        if fixed == between or float(np.linalg.norm(row - average)) <= SUPPORT_TOLERANCE:
            w = (
                None
                if self.whole.zero_variance
                else self.whole.critical * self.whole.standard_error(average)
            )
            return self.whole.report_interval(average, w)
        if self.whole.zero_variance or self.sub.zero_variance:
            return self.report_interval(row, None)
        whole_se = self.whole.standard_error(average)
        sub_se = self.sub.standard_error(row - average)
        error = math.hypot(whole_se, sub_se)
        df = 1 / ((whole_se / error) ** 4 / self.whole.df + (sub_se / error) ** 4 / self.sub.df)
        width = float(stats.t.isf(self.test_level / 2, df)) * error
        return self.report_interval(row, width)
