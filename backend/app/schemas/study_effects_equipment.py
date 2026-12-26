"""Physical equipment inputs and results for a current Effects fit."""

from decimal import Decimal
from fractions import Fraction
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from pydantic import Field, PlainSerializer

from app.core.study_limits import PLANNING_LIMITS
from app.schemas.common import Closed, ClosedStrict, Digest
from app.schemas.experiment_design import stored_decimal
from app.schemas.study_effects_candidates import RunsPerUnit

# A fitted half-range can have 19 fractional places. A binary64 coordinate adds up to 324.
SETTING_PLACES = 19 + 324
EQUIPMENT_VALUE_LENGTH = 1 + 38 + 1 + SETTING_PLACES


class EffectsEquipmentInputs(ClosedStrict):
    """Bind one optimization objective to all active limits, even on a filtered read."""

    inputs_digest: Digest
    objective: Literal["maximize", "minimize"]
    block_required: bool


class EquipmentValue(ClosedStrict):
    value: str = Field(max_length=EQUIPMENT_VALUE_LENGTH)
    half_width: str = Field(max_length=41)


class EquipmentInputError(ValueError):
    """An invalid physical setting or grid for a fitted factor."""


class EquipmentAxis(ClosedStrict):
    """Physical increments anchored at the low endpoint, including both endpoints."""

    low: str = Field(max_length=41)
    high: str = Field(max_length=41)
    step: str = Field(max_length=41)
    half_width: str = Field(default="0", max_length=41)

    def point_count(self, factor: str) -> int:
        """Check the axis with its fitted label and count both endpoints exactly."""
        try:
            for value in (self.low, self.high, self.step, self.half_width):
                stored_decimal(value, f"Values for {factor}")
        except ValueError as exc:
            raise EquipmentInputError(str(exc)) from exc
        span, step = Fraction(self.high) - Fraction(self.low), Fraction(self.step)
        if span < 0:
            raise EquipmentInputError(
                f"Enter a high value at least as large as the low value for {factor}."
            )
        if step <= 0 or span % step:
            raise EquipmentInputError(
                f"Use a positive increment for {factor} that divides the low-to-high span exactly."
            )
        if Decimal(self.half_width) < 0:
            raise EquipmentInputError(f"Enter a nonnegative tolerance for {factor}.")
        return span // step + 1


class EquipmentRequest(Closed):
    response_id: UUID
    inputs_digest: Digest
    execution_block: str | None = Field(None, min_length=1, max_length=120)


class EquipmentSettingRequest(EquipmentRequest):
    setting: dict[UUID, EquipmentValue] = Field(min_length=1, max_length=PLANNING_LIMITS["factors"])


class EquipmentGridRequest(EquipmentRequest):
    axes: dict[UUID, EquipmentAxis] = Field(min_length=1, max_length=PLANNING_LIMITS["factors"])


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


type GridStatus = Literal["optimal", "infeasible", "budget_exhausted", "unresolved"]


class EquipmentGrid(TypedDict):
    """Best checked centers and the scope of each decision, in reporting units."""

    # A decimal grid can exceed the largest exact JavaScript integer.
    total_points: Annotated[int, PlainSerializer(str, return_type=str)]
    evaluated_points: int
    feasible_points: int
    pointwise_status: GridStatus
    pointwise: EquipmentCheck | None
    rejected_example: EquipmentPoint | None
    checked_boxes: int
    robust_status: GridStatus
    robust: EquipmentPoint | None
    robust_bound: float | None


class EffectsEquipmentRead(ClosedStrict):
    response_id: UUID
    inputs_digest: Digest
    execution_block: str | None
    limited_responses: dict[UUID, str]
    limit_runs_per_unit: dict[UUID, RunsPerUnit | None]
    result: EquipmentCheck | EquipmentGrid
