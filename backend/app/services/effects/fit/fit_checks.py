"""Check the fitted Effects model against pure error at repeated design points."""

import math
from collections.abc import Callable

import numpy as np
from scipy import special

from app.schemas.study_effects import EffectsFitCheck, EffectsFitChecks, FitWarning
from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.tolerances import PROJECTION_ZERO_TOLERANCE, ZERO_VARIANCE_RATIO


def _pure_error(
    fit: EffectsOLS, points: np.ndarray, blocks: np.ndarray
) -> tuple[EffectsFitCheck, float]:
    """Compute pure error from repeated design points after removing additive blocks."""
    _, settings, counts = np.unique(points, axis=0, return_inverse=True, return_counts=True)
    if len(counts) == len(points):
        return EffectsFitCheck(sum_of_squares=0.0, df=0, reason="no_repeated_design_points"), 0.0

    group_count = len(counts)
    y_means = np.array(
        [math.fsum(fit.y[settings == g].tolist()) / int(counts[g]) for g in range(group_count)]
    )
    y_within = fit.y - y_means[settings]

    if blocks.shape[1]:
        block_totals = np.zeros((group_count, blocks.shape[1]))
        np.add.at(block_totals, settings, blocks)
        u, singular, _ = np.linalg.svd(
            blocks - (block_totals / counts[:, None])[settings], full_matrices=False
        )
        rank = int(
            np.count_nonzero(
                singular > float(singular.max(initial=0.0)) * PROJECTION_ZERO_TOLERANCE
            )
        )
        df = len(points) - group_count - rank
        if not df:
            return EffectsFitCheck(sum_of_squares=0.0, df=0, reason="no_pure_error_df"), 0.0
        basis = u[:, :rank]
        pure_resid = y_within - basis @ (basis.T @ y_within) if rank else y_within
    else:
        df, pure_resid = len(points) - group_count, y_within

    pure_norm = float(np.linalg.norm(pure_resid))
    if pure_norm / math.sqrt(df) <= ZERO_VARIANCE_RATIO * fit.spread:
        return EffectsFitCheck(sum_of_squares=0.0, df=df, reason="zero_pure_error"), 0.0
    pure_ss = pure_norm * pure_norm
    if not math.isfinite(pure_ss) or pure_ss == 0.0:
        raise OverflowError("Pure error sum of squares exceeds the reporting range")
    if fit.rss and abs(pure_ss - fit.rss) <= fit.rss * PROJECTION_ZERO_TOLERANCE:
        pure_ss = fit.rss
    return EffectsFitCheck(sum_of_squares=pure_ss, df=df, reason=None), pure_ss


def _test(ss: float, df: int, pure_error: EffectsFitCheck, pure: float) -> EffectsFitCheck:
    if df == 0:
        return EffectsFitCheck(sum_of_squares=ss, df=df, reason="no_lack_of_fit_df")
    if pure_error.reason is not None:
        return EffectsFitCheck(sum_of_squares=ss, df=df, reason=pure_error.reason)
    if ss < 0:
        return EffectsFitCheck(df=df)
    assert pure_error.df is not None
    statistic = (ss * pure_error.df) / (pure * df)
    if not math.isfinite(statistic):
        statistic = None
    share = pure / (pure + ss)
    return EffectsFitCheck(
        sum_of_squares=ss,
        df=df,
        f_statistic=statistic,
        p_value=float(special.betainc(pure_error.df / 2, df / 2, share)),
    )


def _curvature(
    fit: EffectsOLS,
    pure_error: tuple[EffectsFitCheck, float],
    points: np.ndarray,
    blocks: np.ndarray,
    design: EffectsDesign,
    two_factor_matrix: Callable[[], np.ndarray],
) -> EffectsFitCheck:
    codes = np.array(
        [[codes[cell[i - design.offset]] for i, codes in design.codes.items()] for cell in points]
    )
    center = (codes == 0).all(axis=1)
    if not center.any() or any(set(column) != {-1.0, 1.0} for column in codes[~center].T):
        return EffectsFitCheck(reason="curvature_not_applicable")

    corners, indices = np.unique(points[~center], axis=0, return_inverse=True)
    weights = np.zeros((len(points), len(corners)))
    weights[~center, indices] = 1.0
    category = [i - design.offset for i in design.categorical]
    matches = (points[center][:, None, category] == corners[:, category]).all(axis=2)
    weights[center] = matches / matches.sum(axis=1, keepdims=True).clip(min=1)
    basis = np.column_stack([weights, blocks])
    indicator = center.astype(float)
    beta, _, rank, _ = np.linalg.lstsq(basis, indicator, rcond=None)
    if (
        np.linalg.matrix_rank(np.column_stack([basis, indicator])) != rank + 1
        or np.linalg.matrix_rank(np.column_stack([fit.x, indicator])) != fit.x.shape[1] + 1
    ):
        return EffectsFitCheck(reason="curvature_not_estimable")

    contrast = indicator - basis @ beta
    norm = float(np.linalg.norm(contrast))
    columns = two_factor_matrix()
    if (np.abs(contrast @ columns) > 1e-9 * norm * np.linalg.norm(columns, axis=0)).any():
        return EffectsFitCheck(reason="curvature_not_estimable")
    check, pure = pure_error
    if pure > fit.rss:
        return EffectsFitCheck(df=1)
    ss = fit.sum_of_squares(contrast * ((contrast @ fit.residuals) / norm**2), fit.residuals)
    return _test(ss, 1, check, pure)


def study_fit_checks(
    fit: EffectsOLS,
    design: EffectsDesign,
    cells: list[tuple[Level, ...]],
    *,
    all_numeric_coded: bool,
    two_factor_matrix: Callable[[], np.ndarray],
) -> tuple[EffectsFitChecks, list[FitWarning]]:
    """Return checks and warnings on the units and analysis scale of the fit."""
    points = np.array([cell[design.offset :] for cell in cells], dtype=str)
    block_end = design.ends[0] if design.blocked else 1
    blocks = fit.x[:, 1:block_end]
    pure_error, pure = _pure_error(fit, points, blocks)
    assert pure_error.df is not None
    df = fit.df - pure_error.df
    lof_ss = 0.0
    if df:
        lof_ss = fit.rss - pure
        if 0 < lof_ss <= PROJECTION_ZERO_TOLERANCE * fit.rss:
            lof_ss = 0.0
    lack_of_fit = _test(lof_ss, df, pure_error, pure)
    curvature = (
        _curvature(fit, (pure_error, pure), points, blocks, design, two_factor_matrix)
        if design.codes and all_numeric_coded
        else EffectsFitCheck(reason="curvature_not_applicable")
    )
    warnings: list[FitWarning] = []
    if lack_of_fit.p_value is not None and lack_of_fit.p_value < fit.test_level:
        warnings.append("lack_of_fit_resolved")
    if curvature.p_value is not None and curvature.p_value < fit.test_level:
        warnings.append("curvature_resolved")
    checks = EffectsFitChecks(pure_error=pure_error, lack_of_fit=lack_of_fit, curvature=curvature)
    return checks, warnings
