"""Predict settings and check support and response limits for an Effects fit."""

import math
from collections.abc import Mapping, Sequence
from typing import Literal, NotRequired, TypedDict

from scipy.stats import t

from app.services.study_effects_design import EffectsDesign, Level
from app.services.study_effects_ols import EffectsOLS

__all__ = [
    "BlockSpread",
    "LimitVerdict",
    "SettingPrediction",
    "SettingSupport",
    "block_spread",
    "limit_verdict",
    "predict_setting",
]

TOLERANCE = 1e-9
Bounds = tuple[float, float]


class SettingSupport(TypedDict):
    """Support for the prediction row against the response's fitted units."""

    status: Literal["tested", "untested", "outside_range", "hidden_extrapolation"]
    leverage: float
    max_leverage: float
    factors: NotRequired[tuple[str, ...]]
    message: NotRequired[str]


class SettingPrediction(TypedDict):
    """A pointwise prediction and its bounds on the response scale."""

    estimate: float
    confidence: Bounds
    prediction: Bounds
    one_sided: Bounds
    support: SettingSupport
    runs: int
    block: str | None


class LimitVerdict(TypedDict):
    """The limit call and the response-scale bounds used to make it."""

    verdict: Literal["pass", "fail", "unknown"]
    bounds: Bounds


class BlockSpread(TypedDict):
    """A block difference or ratio, with its multiple of the analysis-scale residual SD."""

    difference: NotRequired[float]
    ratio: NotRequired[float]
    residual_sd_multiple: float


def _support(
    design: EffectsDesign,
    points: set[tuple[str | float, ...]],
    point: tuple[str | float, ...],
    leverage: float,
    maximum: float,
) -> SettingSupport:
    outside = set()
    numeric = tuple(i - design.offset for i in design.codes)
    for i in numeric:
        axis = [float(tested[i]) for tested in points]
        if not min(axis) <= float(point[i]) <= max(axis):
            outside.add(i)
    categories = tuple(i - design.offset for i in design.categorical)
    matching = [tested for tested in points if all(point[i] == tested[i] for i in categories)]
    if not matching:
        outside.update(categories)
    if outside:
        factors = tuple(design.factors[i] for i in sorted(outside))
        return SettingSupport(
            status="outside_range", leverage=leverage, max_leverage=maximum, factors=factors
        )
    if leverage > maximum * (1 + TOLERANCE):
        return SettingSupport(
            status="hidden_extrapolation", leverage=leverage, max_leverage=maximum
        )
    if any(
        all(abs(float(point[i]) - float(tested[i])) <= TOLERANCE for i in numeric)
        for tested in matching
    ):
        return SettingSupport(status="tested", leverage=leverage, max_leverage=maximum)
    return SettingSupport(
        status="untested",
        leverage=leverage,
        max_leverage=maximum,
        message="Within tested ranges. Combination untested.",
    )


def predict_setting(
    design: EffectsDesign,
    fit: EffectsOLS,
    fitted_settings: Sequence[tuple[Level, tuple[str, ...]]],
    setting: Mapping[str, str | float],
    *,
    block: str | None = None,
    runs: int = 1,
) -> SettingPrediction:
    """Predict from planned level names or numeric codes, averaging blocks by default.

    Supply only the (block, levels) pairs that contributed to the response fit.
    """
    if type(runs) is not int or runs < 1:
        raise ValueError("A prediction requires a positive integer run count")
    if block is not None and not any(label == block for label, _ in fitted_settings):
        raise ValueError(f"Unknown block {block!r}")
    if setting.keys() != set(design.factors):
        raise ValueError("A prediction requires one setting for each factor")
    fixed: dict[int, str | float] = {}
    for i, name in enumerate(design.factors, start=design.offset):
        level = setting[name]
        if isinstance(level, str) and level in design.variables[i]:
            fixed[i] = design.codes[i][level] if i in design.codes else level
        elif (
            i in design.codes
            and isinstance(level, (int, float))
            and not isinstance(level, bool)
            and math.isfinite(level)
        ):
            fixed[i] = level
        else:
            raise ValueError(f"Invalid setting {level!r} for factor {name!r}")

    point = tuple(fixed.values())
    if design.blocked and block is not None:
        fixed[0] = block
    row = design.row(fixed)
    weights = row @ fit.r_inv
    leverage = float(weights @ weights)
    estimate, error = fit.estimate(row)
    prediction_width = fit.critical * math.hypot(error, fit.sd / math.sqrt(runs))
    one_sided_width = float(t.isf(fit.test_level, fit.df)) * math.hypot(error, fit.sd)

    def bounds(width: float) -> Bounds:
        return fit.back(estimate - width), fit.back(estimate + width)

    points = {tuple(design.coded_point(levels)) for _, levels in fitted_settings}
    return SettingPrediction(
        estimate=fit.back(estimate),
        confidence=bounds(fit.critical * error),
        prediction=bounds(prediction_width),
        one_sided=bounds(one_sided_width),
        support=_support(design, points, point, leverage, float(fit.leverage.max())),
        runs=runs,
        block=block,
    )


def block_spread(design: EffectsDesign, fit: EffectsOLS) -> BlockSpread | None:
    """Return a warning when the largest block margin difference exceeds the residual SD."""
    if not design.blocked:
        return None
    margins = [fit.estimate(design.row({0: block}))[0] for block in design.variables[0]]
    low, high = min(margins), max(margins)
    spread = high - low
    if spread <= fit.sd:
        return None
    multiple = spread / fit.sd if fit.sd else math.inf
    if fit.log_scale:
        return BlockSpread(ratio=fit.back(spread), residual_sd_multiple=multiple)
    return BlockSpread(difference=spread, residual_sd_multiple=multiple)


def limit_verdict(
    prediction: SettingPrediction, *, lower: float | None = None, upper: float | None = None
) -> LimitVerdict:
    """Judge a response limit from one-new-run bounds on the reported scale."""
    if lower is None and upper is None:
        raise ValueError("A verdict requires at least one response limit")
    if lower is not None and upper is not None:
        if lower >= upper:
            raise ValueError("The lower response limit must be below the upper limit")
        if prediction["runs"] != 1:
            raise ValueError("A range verdict requires a prediction interval for one new run")
        bounds = prediction["prediction"]
    else:
        bounds = prediction["one_sided"]
    low, high = bounds
    lower_limit = -math.inf if lower is None else lower
    upper_limit = math.inf if upper is None else upper
    if high <= lower_limit or low >= upper_limit:
        return LimitVerdict(verdict="fail", bounds=bounds)
    if lower_limit < low and high < upper_limit:
        return LimitVerdict(verdict="pass", bounds=bounds)
    return LimitVerdict(verdict="unknown", bounds=bounds)
