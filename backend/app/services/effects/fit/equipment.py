"""Check physical equipment settings against fitted Effects responses."""

import math
from collections import deque
from collections.abc import Mapping, Sequence
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import islice, product
from operator import itemgetter
from typing import Literal, Self, TypedDict
from uuid import UUID

import numpy as np
from pydantic import Field, model_validator

from app.core.response_objective import ResponseObjective
from app.core.study_levels import study_level_label
from app.schemas.common import ClosedStrict
from app.schemas.experiment_design import stored_decimal
from app.schemas.study_effects import EffectsNumericCoding
from app.services.effects.fit.design import coded_value
from app.services.effects.fit.equipment_bounds import PredictionSurface
from app.services.effects.fit.ols_certify import prediction_covariance_error_bound
from app.services.effects.fit.optimum import ResponseConstraint, supports_optimum_search
from app.services.effects.fit.predictions import EffectsPredictor, SettingPrediction, limit_verdict

__all__ = ["EquipmentAxis", "check_equipment_setting", "search_equipment_grid"]

_MAX_SPLITS = 128
_MAX_POINTS = 4096
_MAX_BOXES = 32
type Coordinates = tuple[Decimal, ...]
type Box = tuple[tuple[Decimal, Decimal], ...]
type PointReason = Literal[
    "outside_range",
    "hidden_extrapolation",
    "limit_not_passed",
    "execution_block_not_fitted",
    "covariance_unresolved",
]
type PointStatus = Literal["pass", "violation", "unresolved"]


class EquipmentPoint(TypedDict):
    natural: dict[str, str]
    coded: dict[str, float]
    status: PointStatus
    estimate: float | None
    reason: PointReason | None
    response_id: UUID | None


class ToleranceCheck(TypedDict):
    status: Literal["pass", "violation", "unresolved", "budget_exhausted"]
    counterexample: EquipmentPoint | None
    splits: int


class EquipmentCheck(TypedDict):
    center: EquipmentPoint
    tolerance: ToleranceCheck


def _replay(
    predictor: EffectsPredictor,
    coded: dict[str, float],
    block: str | None,
    prediction: SettingPrediction,
) -> bool:
    """Rebuild the specified row and reported endpoints independently of predict()."""
    design, fit = predictor.design, predictor.fit
    fixed: dict[int, str | float | None] = dict(zip(design.codes, coded.values(), strict=True))
    if design.blocked:
        fixed[0] = block
    row = design.row(fixed)
    leverage = fit.prediction_leverage(row)
    error = fit.standard_error(row)
    radius = math.hypot(error, fit.sd)
    support = prediction["support"]
    values = (
        prediction["estimate"],
        *prediction["confidence"],
        *prediction["prediction"],
        *prediction["one_sided"],
        leverage,
        support["max_leverage"],
        error,
        fit.origin,
    )
    if not all(map(math.isfinite, values)):
        return False

    mean, low, high = fit.report_interval(row, fit.critical * error)
    return (
        prediction["runs"] == 1
        and prediction["block"] == block
        and prediction["estimate"] == mean
        and prediction["confidence"] == (low, high)
        and prediction["prediction"] == fit.report_interval(row, fit.critical * radius)[1:]
        and prediction["one_sided"]
        == fit.report_interval(row, predictor.one_sided_critical * radius)[1:]
        and support == predictor.region.support(tuple(coded.values()), leverage, block=block)
    )


class _Equipment:
    def __init__(
        self,
        predictor: EffectsPredictor,
        limits: Sequence[ResponseConstraint],
        execution_block: str | None,
    ) -> None:
        design = predictor.design
        if not design.codes or design.categorical:
            raise ValueError("Equipment checks require numeric factors")
        if design.blocked and execution_block is None:
            raise ValueError("execution_block_required")
        if execution_block is not None and not predictor.has_execution_block(execution_block):
            raise ValueError("block_unknown")
        self.block = execution_block
        self.names = design.factors
        self.coding = []
        for name in self.names:
            coding = design.coding[name]
            assert isinstance(coding, EffectsNumericCoding)
            self.coding.append(coding)
        self.surfaces = [PredictionSurface(predictor, None)]
        self.surfaces.extend(PredictionSurface(item.predictor, item) for item in limits)
        self.missing_block = next(
            (
                item.limit.response_id
                for item in limits
                if not predictor.shares_block(item.predictor, execution_block)
            ),
            None,
        )
        self.ranges: list[Box] = []
        for surface in self.surfaces:
            response = surface.predictor
            other = response.design
            if other.factors != self.names or other.coding != design.coding:
                raise ValueError("incompatible_design")
            self.ranges.append(tuple(response.physical_bounds(i) for i in response.region.numeric))

        fits = dict.fromkeys(surface.predictor.fit for surface in self.surfaces)
        self.covariance_verified = all(
            prediction_covariance_error_bound(fit) is not None for fit in fits
        )

    def point(self, point: Coordinates) -> EquipmentPoint:
        natural = dict(zip(self.names, map(study_level_label, point), strict=True))
        coded = {
            name: coded_value(coding, x)
            for name, coding, x in zip(self.names, self.coding, point, strict=True)
        }
        result = EquipmentPoint(
            natural=natural,
            coded=coded,
            status="unresolved",
            estimate=None,
            reason=None,
            response_id=None,
        )
        if self.missing_block is not None:
            result["reason"] = "execution_block_not_fitted"
            result["response_id"] = self.missing_block
            return result
        if not self.covariance_verified:
            result["reason"] = "covariance_unresolved"
            return result
        try:
            with np.errstate(over="raise", invalid="raise"):
                self._evaluate(point, result)
        except (FloatingPointError, OverflowError):
            result["estimate"] = None
        return result

    def _evaluate(self, point: Coordinates, result: EquipmentPoint) -> None:
        coded = result["coded"]
        for surface, ranges in zip(self.surfaces, self.ranges, strict=True):
            response = surface.predictor
            limit = surface.constraint.limit if surface.constraint is not None else None
            if any(not a <= x <= b for x, (a, b) in zip(point, ranges, strict=True)):
                result["reason"] = "outside_range"
                break
            prediction = response.predict(coded, block=self.block)
            if not _replay(response, coded, self.block, prediction):
                raise FloatingPointError("Prediction replay disagrees")
            status = prediction["support"]["status"]
            if status in ("outside_range", "hidden_extrapolation"):
                result["reason"] = status
                break
            if limit is None:
                result["estimate"] = prediction["estimate"]
                continue
            a, b = limit.lower, limit.upper
            verdict = limit_verdict(prediction, lower=a, upper=b)
            low, high = (
                prediction["one_sided"] if a is None or b is None else prediction["prediction"]
            )
            passed = (a is None or low > a) and (b is None or high < b)
            if passed != (verdict["verdict"] == "pass"):
                raise FloatingPointError("Limit replay disagrees")
            if not passed:
                result["reason"] = "limit_not_passed"
                break
        else:
            result["status"] = "pass"
            return
        result["status"] = "violation"
        result["response_id"] = limit.response_id if limit is not None else None

    def tolerance(self, center: EquipmentPoint, widths: Coordinates, budget: int) -> ToleranceCheck:
        if center["status"] != "pass" or not any(widths):
            return ToleranceCheck(
                status=center["status"],
                counterexample=center if center["status"] == "violation" else None,
                splits=0,
            )
        point = tuple(map(Decimal, center["natural"].values()))
        with localcontext(prec=80):
            root = tuple((x - w, x + w) for x, w in zip(point, widths, strict=True))
        for i, (low, high) in enumerate(root):
            if low != high:
                for x in (low, high):
                    probe = self.point((*point[:i], x, *point[i + 1 :]))
                    if probe["status"] != "pass":
                        return self._failure(root, probe, 0)
        pending = deque([root])
        splits = 0
        exhausted = False
        while pending:
            box = pending.popleft()
            if box != root:
                probe = self.point(_middle(box))
                if probe["status"] != "pass":
                    return self._failure(root, probe, splits)
            # Decimal coding is monotone. Keep the probes and subdivisions in physical
            # units so outward rounding can never invent an out-of-box witness.
            bounds = tuple(
                (coded_value(coding, a), coded_value(coding, b))
                for coding, (a, b) in zip(self.coding, box, strict=True)
            )
            # The checked midpoint represents the entire box when every code is constant.
            if all(lo == hi for lo, hi in bounds):
                continue
            try:
                with np.errstate(over="raise", invalid="raise"):
                    if all(surface.passes(self.block, bounds) for surface in self.surfaces):
                        continue
            except (FloatingPointError, OverflowError):
                return ToleranceCheck(status="unresolved", counterexample=None, splits=splits)
            if splits == budget:
                exhausted = True
                continue
            # A narrow axis can dominate leverage when its fitted column is tiny.
            # Balance the fractions remaining on each axis, breaking ties by coded span.
            axis = max(
                (i for i, (lo, hi) in enumerate(bounds) if lo < hi),
                key=lambda i: ((box[i][1] - box[i][0]) / widths[i], bounds[i][1] - bounds[i][0]),
            )
            a, b = box[axis]
            mid = _middle(box)[axis]
            pending.append((*box[:axis], (a, mid), *box[axis + 1 :]))
            pending.append((*box[:axis], (mid, b), *box[axis + 1 :]))
            splits += 1
        return ToleranceCheck(
            status="budget_exhausted" if exhausted else "pass", counterexample=None, splits=splits
        )

    def _failure(self, root: Box, probe: EquipmentPoint, splits: int) -> ToleranceCheck:
        point = tuple(Decimal(probe["natural"][name]) for name in self.names)
        if (
            probe["status"] == "violation"
            and all(lo <= x <= hi for x, (lo, hi) in zip(point, root, strict=True))
            and self.point(point) == probe
        ):
            return ToleranceCheck(status="violation", counterexample=probe, splits=splits)
        return ToleranceCheck(status="unresolved", counterexample=None, splits=splits)


def _middle(box: Box) -> Coordinates:
    # Each exact decimal bisection can add one fractional place.
    with localcontext(prec=80 + _MAX_SPLITS):
        return tuple((a + b) / 2 for a, b in box)


def check_equipment_setting(
    predictor: EffectsPredictor,
    limits: Sequence[ResponseConstraint],
    setting: Mapping[str, str],
    *,
    half_widths: Mapping[str, str],
    execution_block: str | None = None,
) -> EquipmentCheck:
    """Check a physical setting and its closed tolerance box against all supplied fits."""
    equipment = _Equipment(predictor, limits, execution_block)
    if setting.keys() != set(equipment.names) or half_widths.keys() != setting.keys():
        raise ValueError("Supply one physical setting and half-width per factor")
    for name in equipment.names:
        stored_decimal(setting[name], "Equipment settings")
        stored_decimal(half_widths[name], "Equipment half-widths")
    widths = tuple(Decimal(half_widths[name]) for name in equipment.names)
    if any(width < 0 for width in widths):
        raise ValueError("Equipment half-widths must be nonnegative")
    center = equipment.point(tuple(Decimal(setting[name]) for name in equipment.names))
    return EquipmentCheck(center=center, tolerance=equipment.tolerance(center, widths, _MAX_SPLITS))


class EquipmentAxis(ClosedStrict):
    """Physical increments anchored at the low endpoint, including both endpoints."""

    low: str = Field(max_length=41)
    high: str = Field(max_length=41)
    step: str = Field(max_length=41)
    half_width: str = Field(default="0", max_length=41)

    @model_validator(mode="after")
    def check_axis(self) -> Self:
        for value in (self.low, self.high, self.step, self.half_width):
            stored_decimal(value, "Equipment settings")
        span, step = Fraction(self.high) - Fraction(self.low), Fraction(self.step)
        if span < 0 or step <= 0 or span % step:
            raise ValueError("The positive increment must divide the low-to-high span exactly")
        if Decimal(self.half_width) < 0:
            raise ValueError("A physical half-width must be nonnegative")
        return self


type GridStatus = Literal["optimal", "infeasible", "budget_exhausted", "unresolved"]


class EquipmentGrid(TypedDict):
    """Best checked centers and the scope of each decision, in reporting units."""

    total_points: int
    evaluated_points: int
    feasible_points: int
    pointwise_status: GridStatus
    pointwise: EquipmentCheck | None
    checked_boxes: int
    robust_status: GridStatus
    robust: EquipmentPoint | None
    robust_bound: float | None


def search_equipment_grid(
    predictor: EffectsPredictor,
    limits: Sequence[ResponseConstraint],
    axes: Mapping[str, EquipmentAxis],
    *,
    objective: ResponseObjective,
    execution_block: str | None = None,
) -> EquipmentGrid:
    """Rank feasible decimal settings and check the best tolerance boxes in score order."""
    equipment = _Equipment(predictor, limits, execution_block)
    design = predictor.design
    if not supports_optimum_search(design, "full_quadratic", objective):
        raise ValueError("unsupported_objective")
    if not all((i, i) in design.terms for i in design.codes):
        raise ValueError("unsupported_model")
    if axes.keys() != set(equipment.names):
        raise ValueError("Supply a grid axis for each numeric factor")
    ordered = [axes[name] for name in equipment.names]
    widths = tuple(Decimal(axis.half_width) for axis in ordered)
    sizes = [(Fraction(a.high) - Fraction(a.low)) // Fraction(a.step) + 1 for a in ordered]
    total = math.prod(sizes)
    count = min(total, _MAX_POINTS)
    candidates: list[tuple[float, EquipmentPoint]] = []
    unresolved = False
    # product materializes its input pools. Even a single axis can exceed sys.maxsize.
    ranges = (range(min(n, count)) for n in sizes)
    for indices in islice(product(*ranges), count):
        with localcontext(prec=80):
            point = tuple(
                Decimal(a.low) + Decimal(a.step) * i for a, i in zip(ordered, indices, strict=True)
            )
        result = equipment.point(point)
        if result["status"] == "pass":
            assert result["estimate"] is not None
            candidates.append((result["estimate"], result))
        elif result["status"] == "unresolved":
            unresolved = True

    status: GridStatus
    if count < total:
        status = "budget_exhausted"
    elif unresolved:
        status = "unresolved"
    else:
        status = "optimal" if candidates else "infeasible"
    if not candidates:
        return EquipmentGrid(
            total_points=total,
            evaluated_points=count,
            feasible_points=0,
            pointwise_status=status,
            pointwise=None,
            checked_boxes=0,
            robust_status=status,
            robust=None,
            robust_bound=None,
        )

    candidates.sort(key=itemgetter(0), reverse=objective == ResponseObjective.MAXIMIZE)
    winner = candidates[0][1]
    first = equipment.tolerance(winner, widths, _MAX_SPLITS)
    checked = 0
    remaining = _MAX_SPLITS
    cap = min(len(candidates), _MAX_BOXES)
    robust = bound = None
    robust_status: GridStatus = "infeasible"
    for score, center in candidates:
        if checked == cap:
            robust_status = "budget_exhausted"
            if bound is None:
                bound = score
            break
        if checked == 0:
            box = first
        else:
            # Reserve work for later candidates if one neighborhood is inconclusive.
            budget = remaining if checked + 1 == cap else (remaining + 1) // 2
            box = equipment.tolerance(center, widths, budget)
            remaining -= box["splits"]
        checked += 1
        if box["status"] == "violation":
            continue
        if bound is None:
            bound = score
        if box["status"] == "pass":
            robust = center
            if robust_status == "infeasible":
                robust_status = "optimal"
            break
        if box["status"] == "budget_exhausted" or robust_status == "infeasible":
            robust_status = box["status"]

    if status != "optimal":
        robust_status, bound = status, None
    return EquipmentGrid(
        total_points=total,
        evaluated_points=count,
        feasible_points=len(candidates),
        pointwise_status=status,
        pointwise=EquipmentCheck(center=winner, tolerance=first),
        checked_boxes=checked,
        robust_status=robust_status,
        robust=robust,
        robust_bound=bound,
    )
