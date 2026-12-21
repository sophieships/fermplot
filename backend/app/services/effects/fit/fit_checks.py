"""Check the fitted Effects model against pure error at repeated design points."""

from collections.abc import Callable

import numpy as np
from scipy import stats

from app.schemas.study_effects import EffectsFitCheck, EffectsFitChecks, FitCheckReason, FitWarning
from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.ols import EffectsOLS


def _pure_error(fit: EffectsOLS, points: np.ndarray, blocks: np.ndarray) -> EffectsFitCheck:
    _, first, indices, counts = np.unique(
        points, axis=0, return_index=True, return_inverse=True, return_counts=True
    )
    if len(counts) == len(points):
        return EffectsFitCheck(sum_of_squares=0.0, df=0, reason="no_repeated_design_points")

    rows = np.column_stack([fit.y - fit.y[first[indices]], blocks])
    totals = np.zeros((len(counts), rows.shape[1]))
    np.add.at(totals, indices, rows)
    within = rows - (totals / counts[:, None])[indices]
    response, block = within[:, 0], within[:, 1:]
    beta, _, rank, _ = np.linalg.lstsq(block, response, rcond=None)
    df = len(points) - len(counts) - int(rank)
    ss = fit.sum_of_squares(response - block @ beta, response) if df else 0.0
    reason: FitCheckReason | None = None
    if not df:
        reason = "no_pure_error_df"
    elif not ss:
        reason = "zero_pure_error"
    return EffectsFitCheck(sum_of_squares=ss, df=df, reason=reason)


def _test(ss: float, df: int, pure_error: EffectsFitCheck) -> EffectsFitCheck:
    if df == 0:
        return EffectsFitCheck(sum_of_squares=ss, df=df, reason="no_lack_of_fit_df")
    if pure_error.reason is not None:
        return EffectsFitCheck(sum_of_squares=ss, df=df, reason=pure_error.reason)
    assert pure_error.sum_of_squares is not None and pure_error.df is not None
    statistic = (ss / df) / (pure_error.sum_of_squares / pure_error.df)
    return EffectsFitCheck(
        sum_of_squares=ss,
        df=df,
        f_statistic=statistic,
        p_value=float(stats.f.sf(statistic, df, pure_error.df)),
    )


def _curvature(
    fit: EffectsOLS,
    pure_error: EffectsFitCheck,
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
    norm = np.linalg.norm(contrast)
    columns = two_factor_matrix()
    if (np.abs(contrast @ columns) > 1e-9 * norm * np.linalg.norm(columns, axis=0)).any():
        return EffectsFitCheck(reason="curvature_not_estimable")
    ss = fit.sum_of_squares(contrast * ((contrast @ fit.residuals) / norm**2), fit.residuals)
    return _test(ss, 1, pure_error)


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
    pure_error = _pure_error(fit, points, blocks)
    assert pure_error.sum_of_squares is not None and pure_error.df is not None
    df = fit.df - pure_error.df
    lack_of_fit_ss = max(0.0, fit.rss - pure_error.sum_of_squares) if df else 0.0
    lack_of_fit = _test(lack_of_fit_ss, df, pure_error)
    curvature = (
        _curvature(fit, pure_error, points, blocks, design, two_factor_matrix)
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
