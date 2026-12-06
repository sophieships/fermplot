"""The study effects read: the effects model of each response, fitted on read and never stored."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.schemas.analysis_choice_records import ChoiceRecord
from app.schemas.analysis_plans import EffectsModel
from app.schemas.common import ClosedStrict, Digest, FiniteFloat, ResponseModel, Revision
from app.schemas.prepared_study import Freshness, FreshnessReason, RefreshStatus
from app.schemas.retained_inputs import RetainedUnit
from app.schemas.study_summary import CohortExclusion

EffectsExclusion = Literal[CohortExclusion, "validation", "levels_missing", "centre_point_off_grid"]
EffectsRefusalReason = Literal[
    "analysis_plan_missing",
    "no_factors",
    "replicate_group_inconsistent",
    "undeclared_replicates",
    "non_finite_response",
    "non_positive_response",
    "single_level_factor",
    "empty_cell",
    "no_residual_degrees_of_freedom",
    "rank_deficient",
    "interaction_not_estimable",
]
WithheldReason = Literal["responses_not_current", "no_current_values"]


class EffectsTerm(ClosedStrict):
    """One term's nested test; ``factors`` is empty for the block."""

    factors: list[str]
    sum_of_squares: FiniteFloat
    numerator_df: int
    denominator_df: int
    f_statistic: FiniteFloat | None = Field(description="Null when the residual is exactly zero.")
    p_value: FiniteFloat
    resolved: bool


class EffectsCell(ClosedStrict):
    """The model's mean of one combination of factor levels, averaged over the blocks."""

    levels: list[str]
    units: int
    run: bool
    estimate: FiniteFloat
    low: FiniteFloat
    high: FiniteFloat


class EffectsMargin(ClosedStrict):
    """The model's mean at one level of the block (``factor`` null) or of a factor."""

    factor: str | None
    level: str | None
    estimate: FiniteFloat
    low: FiniteFloat
    high: FiniteFloat


class EffectsEffect(ClosedStrict):
    """One level's margin against the reference level's, with its resolution and power."""

    factor: str | None
    level: str | None
    reference: str | None
    estimate: FiniteFloat
    low: FiniteFloat
    high: FiniteFloat
    resolution_threshold: FiniteFloat
    detectable_effect: FiniteFloat
    resolved: bool


class EffectsUnit(ClosedStrict):
    """A unit in the fit and the runs whose values it averages."""

    unit_id: str
    unit_name: str
    run_ids: list[UUID]
    response: FiniteFloat
    value_count: int
    standardised_residual: FiniteFloat | None


class EffectsLeftOut(ClosedStrict):
    """A unit that declares the design but has no value for this response."""

    unit_id: str
    unit_name: str
    run_ids: list[UUID]
    reason: Literal["missing_response"]


class EffectsOutlierTest(ClosedStrict):
    """The test result for the unit with the largest absolute studentized residual."""

    kind: Literal["tested"]
    unit_id: str
    unit_name: str
    studentized_residual: FiniteFloat
    df: int
    p_value: FiniteFloat
    adjusted_p_value: FiniteFloat
    significance_level: FiniteFloat
    flagged: bool


class EffectsOutlierUnavailable(ClosedStrict):
    """The reason a fit has no outlier test result."""

    kind: Literal["unavailable"]
    reason: Literal[
        "insufficient_residual_df",
        "zero_residual_sum_of_squares",
        "exact_fit_without_one_unit",
        "no_defined_residuals",
    ]


class EffectsAlias(ClosedStrict):
    """A correlation between an omitted interaction column and another model column."""

    levels: list[str] = Field(min_length=2, max_length=2)
    with_factors: list[str]
    with_levels: list[str]
    correlation: FiniteFloat
    kind: Literal["full", "partial"]


class EffectsOmittedInteraction(ClosedStrict):
    """A two-factor interaction assumed absent from a main-effects fit."""

    factors: list[str] = Field(min_length=2, max_length=2)
    aliases: list[EffectsAlias]


class EffectsFit(ClosedStrict):
    """The fitted model, with the field names of ``app.services.study_effects``."""

    model_version: int
    model: EffectsModel
    scale: Literal["raw", "log"]
    comparison_family: Literal["each_effect_alone"]
    test_level: FiniteFloat
    power: FiniteFloat
    screening: bool
    factors: list[str]
    residual_sd: FiniteFloat
    residual_df: int
    residual_sum_of_squares: FiniteFloat
    terms: list[EffectsTerm]
    omitted_interactions: list[EffectsOmittedInteraction]
    cells: list[EffectsCell]
    margins: list[EffectsMargin]
    effects: list[EffectsEffect]
    units: list[EffectsUnit]
    left_out: list[EffectsLeftOut]
    outlier_test: Annotated[
        EffectsOutlierTest | EffectsOutlierUnavailable, Field(discriminator="kind")
    ]


class EffectsRefusal(ClosedStrict, ResponseModel):
    """Why there is no number, with the unit, replicate group or term and levels that decided it."""

    reason: EffectsRefusalReason
    unit_id: str | None = None
    unit_name: str | None = None
    replicate_group: str | None = None
    factors: list[str] = Field(default_factory=list)
    levels: list[str | None] = Field(default_factory=list)

    @model_validator(mode="after")
    def named_unit(self) -> Self:
        """Name the unit whenever one decided the refusal."""
        if (self.unit_id is None) != (self.unit_name is None):
            raise ValueError("a refusal names the unit it identifies")
        return self


class EffectsNotCurrentRun(ClosedStrict):
    """A run whose response cell keeps the fit withheld."""

    run_id: UUID
    run_name: str
    freshness: Freshness
    freshness_reasons: list[FreshnessReason]
    refresh_status: RefreshStatus | None


class ResponseEffects(ClosedStrict, ResponseModel):
    """One response's outcome: a fit, a refusal, or a fit withheld until its values are current.

    ``exclusions`` counts the runs that are not units or whose unit is left out of every
    response's fit.
    """

    response_id: UUID
    label: str
    scale: Literal["raw", "log"]
    output_unit: RetainedUnit | None
    analysis_plan_revision: int | None
    convention_version: int | None
    choices: list[ChoiceRecord]
    inputs_digest: Digest | None
    exclusions: dict[EffectsExclusion, Annotated[int, Field(ge=1)]]
    outcome: Literal["fitted", "refused", "withheld"]
    fit: EffectsFit | None = None
    refusal: EffectsRefusal | None = None
    withheld: WithheldReason | None = None
    not_current: list[EffectsNotCurrentRun] = Field(default_factory=list)

    @model_validator(mode="after")
    def one_outcome(self) -> Self:
        """Carry exactly the detail the outcome names."""
        details = {"fitted": self.fit, "refused": self.refusal, "withheld": self.withheld}
        if [name for name, detail in details.items() if detail is not None] != [self.outcome]:
            raise ValueError("an outcome carries its own detail and no other")
        if bool(self.not_current) != (self.withheld == "responses_not_current"):
            raise ValueError("a fit withheld for noncurrent cells names their runs")
        reason = self.refusal.reason if self.refusal is not None else None
        if (self.inputs_digest is None) != (
            reason in ("analysis_plan_missing", "replicate_group_inconsistent")
        ):
            raise ValueError("the digest requires an analysis plan and a formed design")
        return self


class StudyEffectsRead(ClosedStrict):
    """The effects model of each selected active response of one study, at its revisions."""

    experiment_id: UUID
    record_revision: Revision
    context_revision: Revision
    model_version: int
    active_responses: int = Field(ge=0)
    responses: list[ResponseEffects]
