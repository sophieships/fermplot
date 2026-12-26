"""Check the fitted Effects model against pure error at repeated design points."""

from collections.abc import Callable
from fractions import Fraction

import numpy as np
from scipy import special

from app.schemas.study_effects import EffectsFitCheck, EffectsFitChecks, FitCheckReason, FitWarning
from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.refinement import UnrepresentableSum
from app.services.effects.fit.replicate_cycles import replicate_differences, spanning_forest

NESTING_ROUNDING = Fraction(1, 10**12)


def _pure_error(
    fit: EffectsOLS, points: np.ndarray, blocks: np.ndarray
) -> tuple[EffectsFitCheck, Fraction]:
    """Return the check and its sum of squares before rounding to binary64."""
    _, settings, counts = np.unique(points, axis=0, return_inverse=True, return_counts=True)
    if len(counts) == len(points):
        reason: FitCheckReason | None = "no_repeated_design_points"
        return EffectsFitCheck(sum_of_squares=0.0, df=0, reason=reason), Fraction(0)

    members = np.column_stack([1 - blocks.sum(axis=1), blocks])
    width = members.shape[1]
    ends = list(zip(members.argmax(axis=1).tolist(), (settings + width).tolist(), strict=True))
    roots, forest = spanning_forest(ends, width)
    df = len(points) - len(forest)
    if not df:
        return EffectsFitCheck(sum_of_squares=0.0, df=0, reason="no_pure_error_df"), Fraction(0)

    means = fit.means
    assert means is not None
    pure = Fraction(0)
    sums, scale = replicate_differences(means, ends, forest)
    if scale:
        # Eliminate the setting means before the factorization. Its last diagonal
        # entry is the norm left after also removing the blocks.
        columns = np.column_stack(
            [np.delete(members, roots, axis=1), [float(total / scale) for total in sums]]
        )
        totals = np.zeros((len(counts), columns.shape[1]))
        np.add.at(totals, settings, columns)
        within = columns - (totals / counts[:, None])[settings]
        pure = (Fraction(float(np.linalg.qr(within, mode="r")[-1, -1])) * scale) ** 2

    # The fitted model is part of this one. A pure error clearly above the residual
    # means that the residual is wrong, so keep it visible.
    rss = Fraction(fit.residual_total)
    if abs(pure - rss) <= rss * NESTING_ROUNDING:
        pure = rss
    if pure and not float(pure):
        raise UnrepresentableSum
    reason = None if pure else "zero_pure_error"
    return EffectsFitCheck(sum_of_squares=float(pure), df=df, reason=reason), pure


def _test(ss: Fraction, df: int, pure_error: EffectsFitCheck, pure: Fraction) -> EffectsFitCheck:
    if df == 0:
        return EffectsFitCheck(sum_of_squares=float(ss), df=df, reason="no_lack_of_fit_df")
    if pure_error.reason is not None:
        return EffectsFitCheck(sum_of_squares=float(ss), df=df, reason=pure_error.reason)
    if ss < 0:
        return EffectsFitCheck(df=df)
    assert pure_error.df is not None
    try:
        statistic = float(ss * pure_error.df / (pure * df))
    except OverflowError:
        statistic = None
    # The error share stays between zero and one when F is beyond the binary64 range.
    share = float(pure / (pure + ss))
    return EffectsFitCheck(
        sum_of_squares=float(ss),
        df=df,
        f_statistic=statistic,
        p_value=float(special.betainc(pure_error.df / 2, df / 2, share)),
    )


def _curvature(
    fit: EffectsOLS,
    pure_error: tuple[EffectsFitCheck, Fraction],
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
    check, pure = pure_error
    if pure > fit.residual_total:
        return EffectsFitCheck(df=1)
    ss = fit.sum_of_squares(contrast * ((contrast @ fit.residuals) / norm**2), fit.residuals)
    return _test(Fraction(ss), 1, check, pure)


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
    lack_of_fit = _test(
        Fraction(fit.residual_total) - pure if df else Fraction(0), df, pure_error, pure
    )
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
