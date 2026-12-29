"""Predict settings and check support and response limits for an Effects fit."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from functools import cached_property
from itertools import product
from typing import Literal, NotRequired, TypedDict

import numpy as np
from scipy.stats import t

from app.schemas.study_effects import EffectsNumericCoding
from app.schemas.study_effects_candidates import EffectsFittedGrid, RunsPerUnit
from app.services.effects.fit.design import EffectsDesign, Level, coded_value
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.tolerances import PROJECTION_ZERO_TOLERANCE, SUPPORT_TOLERANCE

TOLERANCE = SUPPORT_TOLERANCE
Bounds = tuple[float, float]


def unit_size_range(counts: Sequence[int]) -> RunsPerUnit:
    """Return the range of contributing run counts among nonempty units."""
    return min(counts), max(counts)


class SettingSupport(TypedDict):
    """Support for the prediction row against the response's fitted units."""

    status: Literal["tested", "untested", "outside_range", "hidden_extrapolation"]
    leverage: float
    max_leverage: float
    factors: NotRequired[tuple[str, ...]]
    message: NotRequired[str]


class SettingMean(TypedDict):
    """A fitted mean and its confidence interval on the response scale."""

    estimate: float
    confidence: Bounds | None
    support: SettingSupport


class SettingPrediction(SettingMean):
    """A pointwise prediction and its bounds on the response scale."""

    prediction: Bounds | None
    one_sided: Bounds | None
    runs: int
    block: str | None


class LimitVerdict(TypedDict):
    """The limit call and the response-scale bounds used to make it."""

    verdict: Literal["pass", "fail", "unknown"]
    bounds: Bounds | None


class BlockSpread(TypedDict):
    """A block difference or ratio, with its multiple of the analysis-scale residual SD."""

    difference: NotRequired[float]
    ratio: NotRequired[float]
    residual_sd_multiple: float


@dataclass(frozen=True)
class SettingEvaluation:
    """The point estimate, standard error, and support before back-transformation."""

    fit: EffectsOLS
    centered: float
    error: float
    support: SettingSupport

    @property
    def estimate(self) -> float:
        return self.fit.origin + self.centered

    @property
    def reported(self) -> float:
        """Return the estimate on the response scale."""
        return self.fit.back(self.estimate)

    def mean(self) -> SettingMean:
        return SettingMean(
            estimate=self.reported,
            confidence=self.bounds(self.fit.critical * self.error),
            support=self.support,
        )

    def bounds(self, width: float) -> Bounds | None:
        """Back-transform the endpoints of a symmetric analysis-scale interval."""
        if self.fit.zero_variance:
            return None
        return (
            self.fit.back(self.fit.origin + (self.centered - width)),
            self.fit.back(self.fit.origin + (self.centered + width)),
        )

    def prediction_bounds(self, runs: int) -> Bounds | None:
        """Return the two-sided prediction bounds for a mean of independent units."""
        return self.bounds(self.prediction_half_width(self.fit.critical, runs))

    def prediction_half_width(self, critical: float, runs: int = 1) -> float:
        """Return the analysis-scale distance from the mean to a prediction bound."""
        return critical * math.hypot(self.error, self.fit.sd / math.sqrt(runs))


@dataclass(frozen=True)
class EffectsPredictor:
    """The model and contributing settings of one fitted response."""

    design: EffectsDesign
    fit: EffectsOLS
    settings: Sequence[tuple[Level, tuple[str, ...]]]
    runs_per_unit: RunsPerUnit | None = None

    def physical_bounds(self, axis: int) -> tuple[Decimal, Decimal]:
        """Range of contributed decimal levels before rounding to coded binary64."""
        levels = [Decimal(row[axis]) for _, row in self.settings]
        return min(levels), max(levels)

    def check_physical_range(
        self, support: SettingSupport, settings: Sequence[Mapping[str, str | Decimal]]
    ) -> None:
        """Check all planned decimals even if their coded values round onto an endpoint."""
        outside = []
        for axis in self.region.numeric:
            name = self.design.factors[axis]
            low, high = self.physical_bounds(axis)
            if any(not low <= Decimal(setting[name]) <= high for setting in settings):
                outside.append(name)
        if outside:
            support["status"] = "outside_range"
            support.pop("message", None)
            support["factors"] = tuple(dict.fromkeys([*support.get("factors", ()), *outside]))

    @cached_property
    def fitted_blocks(self) -> frozenset[Level]:
        return frozenset(label for label, _ in self.settings)

    def has_execution_block(self, block: Level) -> bool:
        """A missing label cannot select a row in a model with block indicators."""
        return block in self.fitted_blocks and (block is not None or not self.design.blocked)

    def shares_block(self, other: "EffectsPredictor", block: Level) -> bool:
        """An unblocked fit can still have a single named block."""
        if self.design.blocked:
            return self.has_execution_block(block) and other.has_execution_block(block)
        return not other.design.blocked and self.fitted_blocks == other.fitted_blocks

    @cached_property
    def region(self) -> "FittedRegion":
        """Reuse fitted support across all constraint evaluations for this response."""
        return FittedRegion(self.design, self.fit, self.settings)

    @cached_property
    def one_sided_critical(self) -> float:
        return float(t.isf(self.fit.test_level, self.fit.df))

    def evaluate(
        self, setting: Mapping[str, str | float], *, block: str | None = None
    ) -> SettingEvaluation:
        """Evaluate the prediction row before forming response-scale bounds."""
        design, fit = self.design, self.fit
        if block is not None and block not in self.fitted_blocks:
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
                and isinstance(level, int | float)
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
        support = self.region.support(point, self.region.leverage(row), block=block)
        return SettingEvaluation(fit, fit.centered_estimate(row), fit.standard_error(row), support)

    def predict(
        self, setting: Mapping[str, str | float], *, block: str | None = None, runs: int = 1
    ) -> SettingPrediction:
        """Predict at a setting on this response's fitted region."""
        if type(runs) is not int or runs < 1:
            raise ValueError("A prediction requires a positive integer unit count")
        evaluated = self.evaluate(setting, block=block)
        return SettingPrediction(
            **evaluated.mean(),
            prediction=evaluated.prediction_bounds(runs),
            one_sided=evaluated.bounds(evaluated.prediction_half_width(self.one_sided_critical)),
            runs=runs,
            block=block,
        )


class FittedRegion:
    """The tested ranges, categorical combinations, and leverage bound of one response."""

    def __init__(
        self,
        design: EffectsDesign,
        fit: EffectsOLS,
        fitted_settings: Sequence[tuple[Level, tuple[str, ...]]],
    ) -> None:
        self.design = design
        self.numeric = tuple(i - design.offset for i in design.codes)
        self.categorical = tuple(i - design.offset for i in design.categorical)
        self.fit = fit
        self.max_leverage = float(fit.leverage.max())
        self.leverage_limit = self.max_leverage * (1 + TOLERANCE)
        self.points: dict[tuple[str, ...], set[tuple[float, ...]]] = {}
        self.block_points: dict[tuple[Level, tuple[str, ...]], set[tuple[float, ...]]] = {}
        for block, levels in fitted_settings:
            category = tuple(levels[i] for i in self.categorical)
            point = tuple(codes[levels[i - design.offset]] for i, codes in design.codes.items())
            self.points.setdefault(category, set()).add(point)
            if design.blocked:
                self.block_points.setdefault((block, category), set()).add(point)
        points = (point for group in self.points.values() for point in group)
        self.bounds = tuple((min(axis), max(axis)) for axis in zip(*points, strict=True))

    def leverage(self, row: np.ndarray) -> float:
        return self.fit.prediction_leverage(row)

    def _outside_axes(self, numeric: Sequence[float]) -> list[int]:
        return [
            i
            for i, (value, (low, high)) in enumerate(zip(numeric, self.bounds, strict=True))
            if not low <= value <= high
        ]

    def contains(self, numeric: Sequence[float], leverage: float) -> bool:
        """Check the box and leverage constraint within a fitted categorical combination."""
        return leverage <= self.leverage_limit and not self._outside_axes(numeric)

    def support(
        self, point: tuple[str | float, ...], leverage: float, *, block: Level = None
    ) -> SettingSupport:
        """Classify a coded setting against the fitted response's support."""
        numeric = tuple(float(point[i]) for i in self.numeric)
        category = tuple(str(point[i]) for i in self.categorical)
        matching = self.points.get(category, ())
        outside = [self.numeric[i] for i in self._outside_axes(numeric)]
        if not matching:
            outside.extend(self.categorical)
        maximum = self.max_leverage
        if outside:
            return SettingSupport(
                status="outside_range",
                leverage=leverage,
                max_leverage=maximum,
                factors=tuple(self.design.factors[i] for i in sorted(outside)),
            )
        if leverage > self.leverage_limit:
            return SettingSupport(
                status="hidden_extrapolation", leverage=leverage, max_leverage=maximum
            )
        if self.design.blocked and block is not None:
            matching = self.block_points.get((block, category), ())
        if any(
            all(abs(v - o) <= TOLERANCE for v, o in zip(numeric, tested, strict=True))
            for tested in matching
        ):
            return SettingSupport(status="tested", leverage=leverage, max_leverage=maximum)
        return SettingSupport(
            status="untested",
            leverage=leverage,
            max_leverage=maximum,
            message="Within tested ranges. Combination untested.",
        )


def block_spread(design: EffectsDesign, fit: EffectsOLS) -> BlockSpread | None:
    """Return a warning when the largest block margin difference exceeds the residual SD."""
    if not design.blocked:
        return None
    rows = [design.row({0: level}) for level in design.variables[0]]
    changes = [0.0, *(fit.centered_estimate(row - rows[0]) for row in rows[1:])]
    spread = max(changes) - min(changes)
    if spread <= fit.sd or (fit.zero_variance and spread <= PROJECTION_ZERO_TOLERANCE * fit.spread):
        return None
    multiple = spread / fit.sd if fit.sd else math.inf
    if fit.log_scale:
        return BlockSpread(ratio=fit.back(spread), residual_sd_multiple=multiple)
    return BlockSpread(difference=spread, residual_sd_multiple=multiple)


def fitted_grid(predictor: EffectsPredictor) -> EffectsFittedGrid | None:
    """Sample the block-averaged fit across one or two fully numeric factors."""
    design, fit = predictor.design, predictor.fit
    if design.categorical or len(design.codes) not in (1, 2):
        return None
    region = predictor.region
    axes, grid = [], []
    for i, (name, levels) in enumerate(zip(design.factors, design.codes.values(), strict=True)):
        coding = design.coding[name]
        assert isinstance(coding, EffectsNumericCoding)
        start, end = predictor.physical_bounds(i)
        with localcontext(prec=50):
            axis = [float(start + (end - start) * step / 24) for step in range(25)]
        if not all(map(math.isfinite, axis)) or len(set(axis)) < 2:
            return None
        planned: dict[float, float | None] = {}
        for level, code in levels.items():
            x = float(level)
            planned[x] = code if x not in planned and start <= Decimal(level) <= end else None
        codes = [
            match
            if (match := planned.get(x)) is not None
            else (
                coded_value(coding, natural)
                if start <= (natural := Decimal(str(x))) <= end
                else None
            )
            for x in axis
        ]
        axes.append(axis)
        grid.append(codes)
    estimates: list[float | None] = []
    for coordinates in product(*reversed(grid)):
        point = tuple(x for x in reversed(coordinates) if x is not None)
        value = None
        if len(point) == len(coordinates):
            row = design.row(dict(zip(design.codes, point, strict=True)))
            if region.contains(point, region.leverage(row)):
                try:
                    value = fit.back(fit.origin + fit.centered_estimate(row))
                except OverflowError:
                    pass
        estimates.append(value if value is not None and math.isfinite(value) else None)
    return EffectsFittedGrid(factors=list(design.factors), axes=axes, estimates=estimates)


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
            raise ValueError("A range verdict requires a prediction interval for one new unit")
        bounds = prediction["prediction"]
    else:
        bounds = prediction["one_sided"]
    if bounds is None:
        return LimitVerdict(verdict="unknown", bounds=None)
    low, high = bounds
    lo = -math.inf if lower is None else lower
    hi = math.inf if upper is None else upper
    verdict: Literal["pass", "fail", "unknown"] = (
        "fail" if high <= lo or low >= hi else "pass" if lo < low and high < hi else "unknown"
    )
    return LimitVerdict(verdict=verdict, bounds=bounds)
