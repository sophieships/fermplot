"""Requests and reproducible comparisons for quantitative experiment designs."""

from datetime import datetime
from decimal import Decimal, localcontext
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.core.listing import OffsetPage
from app.core.study_limits import PLANNING_LIMITS
from app.schemas.analysis_plans import AnalysisPlanFactorCoding, EffectsModel
from app.schemas.choice_coverage import choice_bearing
from app.schemas.common import (
    Closed,
    Digest,
    FiniteFloat,
    FiniteNumber,
    JsonInteger,
    ResponseModel,
    Revision,
)
from app.schemas.experiment_design import ConditionValue, stored_decimal


class PlannerFactor(Closed):
    """A quantitative axis with exact limits and optional low-anchored increments."""

    factor_id: UUID
    low: str = Field(max_length=41)
    high: str = Field(max_length=41)
    step: str | None = Field(None, max_length=41)

    def coding(self) -> AnalysisPlanFactorCoding:
        return AnalysisPlanFactorCoding(factor_id=self.factor_id, coding="number")

    def assignment(self, unit_id: UUID, value: str) -> ConditionValue:
        return ConditionValue(
            unit_id=unit_id, factor_id=self.factor_id, kind="planned", value_numeric=value
        )

    @model_validator(mode="after")
    def check_range(self) -> Self:
        """Validate the decimal grid before coding its coordinates."""
        for value in (self.low, self.high, self.step):
            stored_decimal(value, "Factor limits and steps")
        if Decimal(self.low) >= Decimal(self.high):
            raise ValueError("A factor's high setting must exceed its low setting")
        with localcontext() as context:
            context.prec = 80
            if self.step is not None and (
                Decimal(self.step) <= 0
                or (Decimal(self.high) - Decimal(self.low)) % Decimal(self.step)
            ):
                raise ValueError("The step must be positive and divide the factor range exactly")
        return self


class PlannerDesign(Closed):
    """Shared quantitative model, budget and run order."""

    factors: list[PlannerFactor] = Field(min_length=1, max_length=11)
    model: EffectsModel = "main_effects"
    interaction_factor_ids: list[UUID] = Field(default_factory=list, max_length=2)
    term: list[UUID] = Field(min_length=1, max_length=2)
    capacity: JsonInteger = Field(ge=1, le=PLANNING_LIMITS["planned_units"], strict=True)
    reserve: JsonInteger = Field(0, ge=0, le=PLANNING_LIMITS["planned_units"], strict=True)
    seed: JsonInteger = Field(1, ge=0, le=2147483647, strict=True)
    placement: Literal["random", "spaced"] = "random"

    @model_validator(mode="after")
    def check_design(self) -> Self:
        """Require a protected term in the declared model and a valid randomization."""
        ids = {factor.factor_id for factor in self.factors}
        if len(ids) != len(self.factors) or not set(self.term).issubset(ids):
            raise ValueError("Choose distinct factors and a coefficient in this design")
        if self.model == "two_factor_interactions" and len(ids) < 2:
            raise ValueError("Interactions require at least two factors")
        pair = set(self.interaction_factor_ids)
        if pair and (
            len(pair) != 2 or not pair.issubset(ids) or self.model != "two_factor_interactions"
        ):
            raise ValueError("Select two distinct factors for the chosen interaction")
        if len(self.term) == 2 and (
            self.model == "main_effects"
            or (self.term[0] == self.term[1] and self.model != "full_quadratic")
            or (pair and set(self.term) != pair)
        ):
            raise ValueError("The chosen coefficient is absent from this model")
        if len(ids) > 6 and self.model != "main_effects" and not pair:
            raise ValueError("Use at most six factors for a whole interaction or quadratic family")
        return self

    def term_indices(self, factors: list[UUID]) -> tuple[int, ...]:
        ids = [axis.factor_id for axis in self.factors]
        return tuple(sorted(ids.index(identity) for identity in factors))


@choice_bearing()
class PlannerRequest(PlannerDesign):
    """Compare independent runs under a quantitative model and an assumed residual SD."""

    noise: FiniteNumber = Field(gt=0, le=1e100)
    effect: FiniteNumber = Field(gt=0, le=1e100)
    count: JsonInteger = Field(ge=1, le=128, strict=True)
    centers: JsonInteger = Field(0, ge=0, le=128, strict=True)
    response_id: UUID | None = None
    block_label: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = None

    @model_validator(mode="after")
    def check_centers(self) -> Self:
        if self.centers > self.count:
            raise ValueError("Center runs count toward the proposed runs")
        return self


class PlannerRun(ResponseModel):
    """One execution position and its original position before randomization."""

    standard_order: int
    settings: dict[UUID, str]
    center: bool


class PlannerMetrics(ResponseModel):
    """Precision for independent observations under the stated noise and effect."""

    rank: int
    columns: int
    residual_df: int
    estimable: bool
    worst_loss_estimable: bool | None
    worst_loss_full_rank: bool | None
    standard_error: FiniteFloat | None
    power: FiniteFloat | None
    worst_loss_power: FiniteFloat | None
    max_vif: FiniteFloat | None
    max_alias_shift: FiniteFloat | None
    strongest_alias: str | None
    exact_alias_count: int | None
    mean_prediction_se: FiniteFloat | None
    median_prediction_se: FiniteFloat | None
    p90_prediction_se: FiniteFloat | None
    worst_prediction_se: FiniteFloat | None
    center_prediction_se: FiniteFloat | None
    confounded_terms: list[str]


class PlannerEfficiency(ResponseModel):
    """Efficiency over the search grid and all proposals' nonreserved settings."""

    pool: Literal["corners", "quadratic_grid"]
    pool_size: int
    fixed_count: int
    added_count: int
    d_efficiency_lower_bound: FiniteFloat = Field(ge=0, le=1)
    i_efficiency_lower_bound: FiniteFloat = Field(ge=0, le=1)
    c_efficiency_lower_bound: FiniteFloat = Field(ge=0, le=1)


class PlannerProposal(ResponseModel):
    """A complete ordered run sheet and the assumptions for its interpretation."""

    key: str
    runs: list[PlannerRun]
    metrics: PlannerMetrics | None
    warnings: list[str]
    shared_settings: int
    alternative_phase: PlannerMetrics | None
    alternative_label: str | None
    algorithm_version: int = 4
    efficiency: PlannerEfficiency | None = None


class PlannerSummary(ResponseModel):
    """The prior information, capacity and assumptions shared by all sheets."""

    existing_count: int
    contributing_count: int
    pending_unit_ids: list[UUID]
    missing_unit_ids: list[UUID]
    missing_settings: list[dict[UUID, str]]
    response_scale: Literal["raw", "log"] | None
    prediction_block: str | None
    baseline: PlannerMetrics | None
    remaining_capacity: int
    warnings: list[str]


class PlannerPreview(PlannerSummary):
    """A comparison pinned to one snapshot of the study and all planner inputs."""

    digest: Digest
    proposals: list[PlannerProposal]


class PlannerApply(Closed):
    """Select one sheet from the comparison reviewed by this scientist."""

    request: PlannerRequest
    digest: Digest
    key: str = Field(min_length=1, max_length=50)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class PlannerRecord(PlannerSummary):
    """A frozen sheet, its assumptions, and links to the analysis before and after adoption."""

    record_revision: Revision
    created_at: datetime
    actor: str
    actor_principal_id: UUID
    reason: str
    request: PlannerRequest
    proposal: PlannerProposal
    preview_digest: Digest
    prior_revision_id: UUID
    revision_id: UUID
    prior_captures: dict[UUID, UUID]
    factor_labels: dict[UUID, str]
    response_labels: dict[UUID, str]
    response_unit_symbol: str | None
    added_unit_ids: list[UUID]


class PlannerHistory(OffsetPage):
    designs: list[PlannerRecord]
