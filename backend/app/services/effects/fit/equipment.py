"""Check physical equipment settings against fitted Effects responses."""

import math
from collections import deque
from collections.abc import Mapping, Sequence
from decimal import Decimal, localcontext
from typing import Literal, TypedDict
from uuid import UUID

import numpy as np

from app.core.study_levels import study_level_label
from app.schemas.experiment_design import stored_decimal
from app.schemas.study_effects import EffectsNumericCoding
from app.services.effects.fit.design import coded_value
from app.services.effects.fit.equipment_bounds import PredictionSurface
from app.services.effects.fit.optimum import ResponseConstraint
from app.services.effects.fit.predictions import EffectsPredictor, SettingPrediction, limit_verdict

__all__ = ["check_equipment_setting"]

_MAX_SPLITS = 128
type Coordinates = tuple[Decimal, ...]
type Box = tuple[tuple[Decimal, Decimal], ...]
type PointReason = Literal[
    "outside_range", "hidden_extrapolation", "limit_not_passed", "execution_block_not_fitted"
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
                default=None,
            )
            if axis is None:
                return ToleranceCheck(status="unresolved", counterexample=None, splits=splits)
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
