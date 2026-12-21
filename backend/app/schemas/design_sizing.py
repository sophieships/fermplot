"""Inverse sizing for one prespecified contrast on the response analysis scale."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from app.schemas.choice_coverage import choice_bearing
from app.schemas.common import Closed, Digest, FiniteFloat, FiniteNumber, JsonInteger, ResponseModel
from app.schemas.design_planner import PlannerDesign, PlannerRun

Magnitude = Annotated[FiniteNumber, Field(ge=1e-100, le=1e100)]
Probability = Annotated[FiniteFloat, Field(ge=0, le=1)]


class DetectionGoal(Closed):
    kind: Literal["detection"]
    change: Magnitude


class PrecisionGoal(Closed):
    kind: Literal["precision"]
    half_width: Magnitude


class EquivalenceGoal(Closed):
    kind: Literal["equivalence"]
    margin: Magnitude
    true_difference: FiniteNumber

    @model_validator(mode="after")
    def check_alternative(self) -> Self:
        if abs(self.true_difference) >= self.margin:
            raise ValueError("The true difference must lie strictly inside the equivalence limits")
        return self


class PilotNoise(Closed):
    assumption: Literal["independent_transferable_gaussian"]
    sd: Magnitude
    df: JsonInteger = Field(ge=1, le=1_000_000, strict=True)
    confidence: FiniteNumber = Field(gt=0.5, lt=1)


@choice_bearing()
class SizingRequest(PlannerDesign):
    """Size a physical contrast under each declared residual standard deviation."""

    analysis_scale: Literal["raw", "log"]
    goal: DetectionGoal | PrecisionGoal | EquivalenceGoal = Field(discriminator="kind")
    target: FiniteNumber = Field(gt=0, lt=1)
    noise: list[Magnitude] = Field(default_factory=list, max_length=4)
    pilot: PilotNoise | None = None

    @model_validator(mode="after")
    def check_scenarios(self) -> Self:
        if not self.noise and self.pilot is None:
            raise ValueError("Supply a residual SD or a transferable pilot")
        if self.reserve >= self.capacity:
            raise ValueError("Leave at least one slot after the confirmation reserve")
        return self


class NoiseScenario(ResponseModel):
    source: Literal["declared", "pilot", "pilot_upper"]
    sd: FiniteFloat


class SizingMetric(ResponseModel):
    """Probabilities in scenario order, conditional on this sheet and its coding."""

    standard_error: FiniteFloat
    probability: Probability | None
    worst_loss_standard_error: FiniteFloat | None
    worst_loss_probability: Probability | None


class SizingFamily(ResponseModel):
    family: str
    base_count: int
    allocation: Literal["balanced", "extra_centers"]


LossStatus = Literal["estimable", "no_residual_df", "rank_loss"]


class SizedDesign(ResponseModel):
    count: int
    remaining_capacity: int
    layout: SizingFamily
    runs: list[PlannerRun]
    residual_df: int
    pure_error_df: int
    lack_of_fit_df: int
    loss_status: LossStatus
    metrics: list[SizingMetric]


CountStatus = Literal[
    "insufficient_df",
    "two_levels_only",
    "midpoint_unavailable",
    "no_layout",
    "rank_loss",
    "below_target",
    "unresolved",
    "qualified",
    "after_first_found",
    "limit_exhausted",
]


class CountRange(ResponseModel):
    first: int
    last: int
    status: CountStatus


LossPolicy = Literal["intact", "any_one_loss"]


class SizingResult(ResponseModel):
    """Lowest count found within the listed layouts, without a global minimum claim."""

    digest: Digest | None = None
    first_found: SizedDesign | None
    ranges: list[CountRange]


Contrast = Literal["high_minus_low", "difference_of_differences", "endpoint_average_minus_midpoint"]


class SizingSummary(ResponseModel):
    algorithm_version: Literal[1] = 1
    scope: Literal["listed_layouts_only"] = "listed_layouts_only"
    errors: Literal["independent_gaussian_common_sd"] = "independent_gaussian_common_sd"
    alpha: FiniteFloat = 0.05
    contrast: Contrast
    coefficient_multiplier: int
    scenarios: list[NoiseScenario]
    layouts: list[SizingFamily]
    count_limit: int
    warnings: list[str] = Field(default_factory=list)


class SizingSelection(SizingSummary):
    request: SizingRequest
    policy: LossPolicy
    proposal: SizedDesign
    ranges: list[CountRange]


class SizingRead(SizingSummary):
    inputs: SizingRequest
    response_label: str | None = None
    response_unit_symbol: str | None = None
    intact: SizingResult
    any_one_loss: SizingResult
