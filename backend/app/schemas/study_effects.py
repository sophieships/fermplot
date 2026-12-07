"""Effects model outcomes fitted on read or retained as evidence."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.core.artifact_vocabulary import EffectsCaptureCause
from app.schemas.analysis_choice_records import ChoiceRecord
from app.schemas.analysis_plans import AnalysisPlanEquivalenceTarget, EffectsModel
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, Digest, FiniteFloat, ResponseModel, Revision
from app.schemas.prepared_study import Freshness, FreshnessReason, RefreshStatus
from app.schemas.retained_inputs import RetainedUnit
from app.schemas.study_summary import CohortExclusion

EffectsExclusion = Literal[CohortExclusion, "validation", "levels_missing", "centre_point_off_grid"]
EffectsRefusalReason = Literal[
    "analysis_plan_missing",
    "no_factors",
    "replicate_group_inconsistent",
    "factor_units_differ",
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
EffectAdjustment = Literal["dunnett", "hsu", "tukey_kramer", "pointwise"]
EffectPriority = Literal["primary", "secondary"]
EffectBestCall = Literal["best", "not_best", "could_be_best"]
_COMPARISON_VALUE = NotAChoice("Reports a value or identifier from the fitted comparison.")


class EffectsTerm(ClosedStrict):
    """One term's nested test; ``factors`` is empty for the block."""

    factors: Annotated[
        list[str], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    sum_of_squares: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    numerator_df: Annotated[int, NotAChoice("Reports a value or identifier from the fitted model.")]
    denominator_df: Annotated[
        int, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    f_statistic: Annotated[
        FiniteFloat | None, NotAChoice("Reports a value or identifier from the fitted model.")
    ] = Field(description="Null when the residual is exactly zero.")
    p_value: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    resolved: Annotated[bool, NotAChoice("Reports a value or identifier from the fitted model.")]


class EffectsCell(ClosedStrict):
    """The model's mean of one combination of factor levels, averaged over the blocks."""

    levels: Annotated[list[str], NotAChoice("Reports a value or identifier from the fitted model.")]
    units: Annotated[int, NotAChoice("Reports a value or identifier from the fitted model.")]
    run: Annotated[bool, NotAChoice("Reports whether the cell has a fitted unit.")]
    estimate: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    low: Annotated[FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")]
    high: Annotated[FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")]


class EffectsMargin(ClosedStrict):
    """The model's mean at one level of the block (``factor`` null) or of a factor."""

    factor: Annotated[
        str | None, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    level: Annotated[str | None, NotAChoice("Reports a value or identifier from the fitted model.")]
    estimate: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    low: Annotated[FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")]
    high: Annotated[FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")]


class EffectsInteractionMeans(ClosedStrict):
    """Means at each pair of factor levels, averaged over the other factors and blocks."""

    factors: Annotated[list[str], NotAChoice("Names the two factors in the plot.")] = Field(
        min_length=2, max_length=2
    )
    cells: list[EffectsCell]


class EffectsEffect(ClosedStrict):
    """A contrast between fitted margins or a comparison with the best."""

    factor: Annotated[str | None, _COMPARISON_VALUE]
    level: Annotated[str | None, _COMPARISON_VALUE]
    reference: Annotated[str | None, _COMPARISON_VALUE]
    estimate: Annotated[FiniteFloat, _COMPARISON_VALUE]
    low: Annotated[FiniteFloat, _COMPARISON_VALUE]
    high: Annotated[FiniteFloat, _COMPARISON_VALUE]
    resolution_threshold: FiniteFloat | None
    detectable_effect: FiniteFloat | None
    resolved: Annotated[bool, NotAChoice("Reports the significance decision for this contrast.")]
    adjustment: EffectAdjustment | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    priority: Annotated[
        EffectPriority | None, NotAChoice("Identifies the order of the leading comparisons.")
    ] = Field(default=None, exclude_if=lambda value: value is None)
    best_vs_runner_up: Annotated[
        bool, NotAChoice("Identifies the comparison between the best level and the runner-up.")
    ] = Field(default=False, exclude_if=lambda value: not value)
    best_call: Annotated[
        EffectBestCall | None, NotAChoice("Reports the comparison with the best decision.")
    ] = Field(default=None, exclude_if=lambda value: value is None)


class EffectsUnit(ClosedStrict):
    """A unit in the fit and the runs whose values it averages."""

    unit_id: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    unit_name: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    run_ids: Annotated[
        list[UUID], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    response: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    value_count: Annotated[int, NotAChoice("Reports a value or identifier from the fitted model.")]
    standardised_residual: Annotated[
        FiniteFloat | None, NotAChoice("Reports a value or identifier from the fitted model.")
    ]


class EffectsLeftOut(ClosedStrict):
    """A unit that declares the design but has no value for this response."""

    unit_id: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    unit_name: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    run_ids: Annotated[
        list[UUID], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    reason: Annotated[
        Literal["missing_response"],
        NotAChoice("Reports a value or identifier from the fitted model."),
    ]


class EffectsOutlierTest(ClosedStrict):
    """The test result for the unit with the largest absolute studentized residual."""

    kind: Annotated[
        Literal["tested"], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    unit_id: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    unit_name: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    studentized_residual: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    df: Annotated[int, NotAChoice("Reports a value or identifier from the fitted model.")]
    p_value: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    adjusted_p_value: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    significance_level: Annotated[FiniteFloat, NotAChoice("Echoes the fit's test level.")]
    flagged: Annotated[bool, NotAChoice("Reports a value or identifier from the fitted model.")]


class EffectsOutlierUnavailable(ClosedStrict):
    """The reason a fit has no outlier test result."""

    kind: Annotated[
        Literal["unavailable"], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    reason: Annotated[
        Literal[
            "insufficient_residual_df",
            "zero_residual_sum_of_squares",
            "exact_fit_without_one_unit",
            "no_defined_residuals",
        ],
        NotAChoice("Reports a value or identifier from the fitted model."),
    ]


class EffectsAlias(ClosedStrict):
    """A correlation between an omitted interaction column and another model column."""

    levels: Annotated[
        list[str | None], NotAChoice("Reports a value or identifier from the fitted model.")
    ] = Field(min_length=2, max_length=2)
    with_factors: Annotated[
        list[str], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    with_levels: Annotated[
        list[str | None], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    correlation: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    kind: Annotated[
        Literal["full", "partial"],
        NotAChoice("Reports a value or identifier from the fitted model."),
    ]


class EffectsOmittedInteraction(ClosedStrict):
    """A two-factor interaction assumed absent from a main-effects fit."""

    factors: Annotated[
        list[str], NotAChoice("Reports a value or identifier from the fitted model.")
    ] = Field(min_length=2, max_length=2)
    aliases: list[EffectsAlias]


class EffectsCategoricalCoding(ClosedStrict):
    """Treatment coding against the first planned level."""

    kind: Literal["categorical"]


class EffectsNumericCoding(ClosedStrict):
    """Center and half-range in the planned levels' natural units."""

    kind: Literal["numeric"]
    center: Annotated[Decimal, NotAChoice("Calculated from the planned levels.")]
    half_range: Annotated[Decimal, NotAChoice("Calculated from the planned levels.")]
    unit: Annotated[str | None, NotAChoice("Reports the planned levels' unit.")]


class EffectsDesignPoint(ClosedStrict):
    """One admitted design unit's factor levels and model coordinates."""

    unit_id: Annotated[str, NotAChoice("Identifies the design unit.")]
    block: Annotated[str | None, NotAChoice("Reports the design unit's declared block.")]
    center: Annotated[bool, NotAChoice("Reports the design unit's center point designation.")]
    levels: Annotated[list[str], NotAChoice("Reports planned levels in factor order.")]
    coded: Annotated[list[FiniteFloat | str], NotAChoice("Reports coordinates in factor order.")]


FitCheckReason = Literal[
    "no_repeated_design_points",
    "no_pure_error_df",
    "zero_pure_error",
    "no_lack_of_fit_df",
    "curvature_not_applicable",
    "curvature_not_estimable",
]
FitWarning = Literal["lack_of_fit_resolved", "curvature_resolved"]

_FIT_CHECK_OUTPUT = NotAChoice("Reports a fit check result on the fitted units.")


class EffectsFitCheck(ClosedStrict, ResponseModel):
    """Sum of squares and degrees of freedom, with a test or its unavailability reason."""

    sum_of_squares: Annotated[FiniteFloat | None, _FIT_CHECK_OUTPUT] = None
    df: Annotated[int | None, _FIT_CHECK_OUTPUT] = None
    f_statistic: Annotated[FiniteFloat | None, _FIT_CHECK_OUTPUT] = None
    p_value: Annotated[FiniteFloat | None, _FIT_CHECK_OUTPUT] = None
    reason: Annotated[FitCheckReason | None, _FIT_CHECK_OUTPUT] = None


class EffectsFitChecks(ClosedStrict):
    """Pure error and the two checks that use it as their error term."""

    pure_error: EffectsFitCheck
    lack_of_fit: EffectsFitCheck
    curvature: EffectsFitCheck


_CANONICAL_OUTPUT = NotAChoice("Reports the canonical analysis of the fitted surface.")


class EffectsStationaryCoordinate(ClosedStrict):
    """A stationary coordinate and its position relative to the planned range."""

    factor: Annotated[str, _CANONICAL_OUTPUT]
    coded: Annotated[FiniteFloat, _CANONICAL_OUTPUT]
    natural: Annotated[Decimal, _CANONICAL_OUTPUT]
    in_range: Annotated[bool, _CANONICAL_OUTPUT]


class EffectsStationarySurface(ClosedStrict):
    """The stationary point at one combination of categorical levels."""

    levels: Annotated[list[str], _CANONICAL_OUTPUT]
    stationary_point: Annotated[list[EffectsStationaryCoordinate] | None, _CANONICAL_OUTPUT]


class EffectsCanonicalAnalysis(ClosedStrict):
    """Shared curvature and stationary points of a fitted quadratic."""

    classification: Annotated[Literal["maximum", "minimum", "saddle", "ridge"], _CANONICAL_OUTPUT]
    eigenvalues: Annotated[list[FiniteFloat], _CANONICAL_OUTPUT]
    surfaces: list[EffectsStationarySurface]


class EffectsEquivalenceResult(ClosedStrict):
    """Pointwise two one-sided tests on the response's reporting scale."""

    interval_level: FiniteFloat
    estimate: Annotated[FiniteFloat, NotAChoice("Reports the fitted contrast.")]
    low: Annotated[FiniteFloat, NotAChoice("Reports the interval's lower bound.")]
    high: Annotated[FiniteFloat, NotAChoice("Reports the interval's upper bound.")]
    p_value: Annotated[FiniteFloat, NotAChoice("Reports the larger of the two p-values.")]
    verdict: Annotated[
        Literal["equivalent", "not_shown_equivalent"],
        NotAChoice("Reports the decision from the interval and margin."),
    ]


class EffectsEquivalence(ClosedStrict):
    """An authored target and its result when the fitted design supports the contrast."""

    target: AnalysisPlanEquivalenceTarget
    factor: Annotated[str | None, NotAChoice("Names the factor when it is still active.")]
    after_results: Annotated[bool, NotAChoice("Reports whether the target followed results.")]
    result: EffectsEquivalenceResult | None


@choice_bearing()
class EffectsFit(ClosedStrict):
    """The fitted model, with the field names of ``app.services.study_effects``."""

    model_version: Annotated[int, NotAChoice("Identifies the version of the fitted model.")]
    model: EffectsModel
    scale: Annotated[
        Literal["raw", "log"], NotAChoice("Echoes the scale declared on the response.")
    ]
    comparison_family: Literal["by_factor", "each_effect_alone"]
    best_levels: Annotated[
        dict[str, str], NotAChoice("Reports the best fitted level for each optimizing factor.")
    ] = Field(default_factory=dict, exclude_if=lambda value: not value)
    test_level: FiniteFloat
    power: FiniteFloat
    screening: bool
    factors: Annotated[list[str], NotAChoice("Names the fitted factors in order.")]
    factor_coding: dict[
        str, Annotated[EffectsNumericCoding | EffectsCategoricalCoding, Field(discriminator="kind")]
    ]
    numeric_factor_units: Annotated[
        dict[str, str | None], NotAChoice("Reports units of declared numeric factors.")
    ]
    design_points: list[EffectsDesignPoint]
    residual_sd: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    residual_df: Annotated[int, NotAChoice("Reports a value or identifier from the fitted model.")]
    residual_sum_of_squares: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    terms: list[EffectsTerm]
    omitted_interactions: list[EffectsOmittedInteraction]
    cells: list[EffectsCell]
    interaction_means: list[EffectsInteractionMeans]
    margins: list[EffectsMargin]
    effects: list[EffectsEffect]
    equivalence: list[EffectsEquivalence]
    units: list[EffectsUnit]
    left_out: list[EffectsLeftOut]
    outlier_test: Annotated[
        EffectsOutlierTest | EffectsOutlierUnavailable, Field(discriminator="kind")
    ]
    fit_checks: EffectsFitChecks
    canonical_analysis: Annotated[EffectsCanonicalAnalysis | None, _CANONICAL_OUTPUT]
    warnings: Annotated[list[FitWarning], NotAChoice("Reports resolved fit checks.")]


@choice_bearing()
class EffectsRefusal(ClosedStrict, ResponseModel):
    """Why there is no number, with the unit, replicate group or term and levels that decided it."""

    reason: Annotated[EffectsRefusalReason, NotAChoice("Reports why the read refused.")]
    unit_id: Annotated[str | None, NotAChoice("Identifies the unit that decided the refusal.")] = (
        None
    )
    unit_name: Annotated[str | None, NotAChoice("Names the unit that decided the refusal.")] = None
    replicate_group: Annotated[
        str | None, NotAChoice("Names the replicate group that decided the refusal.")
    ] = None
    factors: Annotated[list[str], NotAChoice("Names the factors that decided the refusal.")] = (
        Field(default_factory=list)
    )
    levels: Annotated[
        list[str | None], NotAChoice("Reports the levels that decided the refusal.")
    ] = Field(default_factory=list)

    units: Annotated[list[str | None], NotAChoice("Reports the conflicting planned units.")] = (
        Field(default_factory=list)
    )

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
            reason
            in ("analysis_plan_missing", "replicate_group_inconsistent", "factor_units_differ")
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


class EffectsCaptureRead(ClosedStrict):
    """The exact response outcome and the provenance of its first capture."""

    id: UUID
    cause: EffectsCaptureCause
    created_at: datetime
    plan_revision_id: UUID
    model_version: int
    response: ResponseEffects
