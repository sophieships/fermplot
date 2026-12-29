"""Authored analysis plan documents, revision commands and history responses."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue, field_validator

from app.core.listing import OffsetPage
from app.core.study_levels import FactorCoding, FactorStratum
from app.core.study_limits import PLANNING_LIMITS
from app.schemas.audit import ChangeReasonPayload
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, Digest, FiniteNumber, JsonInteger, ResponseModel

type PrimaryQuestion = Literal["difference_from_control", "best_condition"]
type EffectsModel = Literal["main_effects", "two_factor_interactions", "full_quadratic"]


class AnalysisPlanFactorCoding(ClosedStrict):
    """The coding authored for one factor identity."""

    factor_id: Annotated[UUID, NotAChoice("Identifies the factor whose coding is set.")] = Field(
        strict=False
    )
    coding: FactorCoding


class AnalysisPlanFactorStratum(ClosedStrict):
    """The randomization stratum authored for one factor identity."""

    factor_id: Annotated[UUID, NotAChoice("Identifies the factor assigned to a stratum.")] = Field(
        strict=False
    )
    stratum: Annotated[FactorStratum, NotAChoice("Declares the factor's randomization stratum.")]


@choice_bearing("AnalysisPlanV1.equivalence_targets")
class AnalysisPlanEquivalenceTarget(ClosedStrict):
    """A response contrast and its declared equivalence margin."""

    response_id: UUID = Field(strict=False)
    factor_id: UUID = Field(strict=False)
    level: str
    reference_level: str
    low: FiniteNumber | None = Field(default=None, exclude_if=lambda value: value is None)
    high: FiniteNumber | None = Field(default=None, exclude_if=lambda value: value is None)
    ratio_low: FiniteNumber | None = Field(default=None, exclude_if=lambda value: value is None)
    ratio_high: FiniteNumber | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def key(self) -> tuple[UUID, UUID, str, str]:
        """Identify the directed contrast within its response."""
        return self.response_id, self.factor_id, self.level, self.reference_level


@choice_bearing("AnalysisPlanV1.response_limits")
class AnalysisPlanResponseLimit(ClosedStrict):
    """Declared lower and upper limits in the response's original units."""

    response_id: Annotated[UUID, NotAChoice("Identifies the response whose limits are set.")] = (
        Field(strict=False)
    )
    lower: FiniteNumber | None = Field(default=None, exclude_if=lambda value: value is None)
    upper: FiniteNumber | None = Field(default=None, exclude_if=lambda value: value is None)


@choice_bearing()
class AnalysisPlanV1(ClosedStrict):
    """Experiment-wide analysis declarations in their canonical document form."""

    schema_version: Annotated[
        JsonInteger, NotAChoice("Identifies the format of the analysis plan.")
    ] = Field(ge=1, le=1)
    primary_question: Annotated[
        PrimaryQuestion | None,
        NotAChoice("Records the plan's question for ordering the reported comparisons."),
    ] = Field(default=None, exclude_if=lambda value: value is None)
    effects_model: EffectsModel | None = Field(default=None, exclude_if=lambda value: value is None)
    model_factor_ids: list[Annotated[UUID, Field(strict=False)]] = Field(
        default_factory=list,
        max_length=PLANNING_LIMITS["factors"],
        exclude_if=lambda value: not value,
    )
    interaction_factor_ids: list[Annotated[UUID, Field(strict=False)]] = Field(
        default_factory=list, max_length=2, exclude_if=lambda value: not value
    )
    factor_codings: list[AnalysisPlanFactorCoding] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    factor_strata: list[AnalysisPlanFactorStratum] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    equivalence_targets: list[AnalysisPlanEquivalenceTarget] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    response_limits: list[AnalysisPlanResponseLimit] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    constrain_candidates: bool = Field(default=False, exclude_if=lambda value: not value)

    @field_validator("model_factor_ids", "interaction_factor_ids")
    @classmethod
    def sort_factor_ids(cls, value: list[UUID]) -> list[UUID]:
        return sorted(value)

    @field_validator("response_limits")
    @classmethod
    def sort_response_limits(
        cls, value: list[AnalysisPlanResponseLimit]
    ) -> list[AnalysisPlanResponseLimit]:
        """Canonicalize the order of response limits."""
        return sorted(value, key=lambda item: item.response_id)

    @field_validator("equivalence_targets")
    @classmethod
    def sort_equivalence_targets(
        cls, value: list[AnalysisPlanEquivalenceTarget]
    ) -> list[AnalysisPlanEquivalenceTarget]:
        """Canonicalize the order of response contrasts."""
        return sorted(value, key=lambda item: item.key)

    @field_validator("factor_strata")
    @classmethod
    def sort_factor_strata(
        cls, value: list[AnalysisPlanFactorStratum]
    ) -> list[AnalysisPlanFactorStratum]:
        """Canonicalize the order of randomization strata."""
        return sorted(value, key=lambda item: item.factor_id)

    @field_validator("factor_codings")
    @classmethod
    def sort_factor_codings(
        cls, value: list[AnalysisPlanFactorCoding]
    ) -> list[AnalysisPlanFactorCoding]:
        """Canonicalize the order of factor declarations."""
        return sorted(value, key=lambda item: item.factor_id)


class AnalysisPlanRevisionInput(ClosedStrict):
    """Internal analysis plan revision fields shared by API and design-carry paths."""

    document: AnalysisPlanV1
    convention_version: JsonInteger | None = None
    correction: bool = False
    correction_evidence: str | None = None
    reason: str | None = None


class AnalysisPlanRevise(AnalysisPlanRevisionInput, ChangeReasonPayload):
    """Replace the authored document and optionally adopt the current conventions."""


class AnalysisPlanFieldChange(ResponseModel):
    """A field's previous and new values at a JSON Pointer."""

    path: str
    before: JsonValue
    after: JsonValue


EffectsCapacityRefusal = Literal[
    "prepared_payload_too_large",
    "prepared_cohort_incomplete",
    "prepared_cohort_over_capacity",
]


class AnalysisPlanResultEvidence(ResponseModel):
    """Time and count of the published results of one response at the revision."""

    first_result_at: datetime
    result_count: int
    effects_refusal: EffectsCapacityRefusal | None = None


class ControlFactor(ResponseModel):
    """A factor as named at revision time, with null for an unresolved planned value."""

    factor_id: UUID
    factor_name: str
    value: str | None


class AnalysisPlanControl(ResponseModel):
    status: Literal["none", "identified", "ambiguous"]
    factors: list[ControlFactor]


class ControlPreview(ResponseModel):
    before: AnalysisPlanControl
    after: AnalysisPlanControl
    changed: bool


class AnalysisPlanRevisionRead(ResponseModel):
    """One immutable analysis plan revision with its provenance and changes."""

    id: UUID
    revision: int
    document: AnalysisPlanV1
    control: AnalysisPlanControl | None
    document_digest: Digest
    convention_version: int
    cause: Literal["first_use", "revision"]
    first_use_operation: str | None
    after_results: bool
    results_evidence: dict[UUID, AnalysisPlanResultEvidence]
    effects_captures: dict[UUID, UUID]
    correction: bool
    correction_evidence: str | None
    reason: str | None
    changed_fields: list[AnalysisPlanFieldChange]
    actor: str
    actor_principal_id: UUID | None
    created_at: datetime


@choice_bearing("AnalysisPlanRead.effects_model_suggestion")
class EffectsModelSuggestion(ClosedStrict):
    """The default Effects model and what the design units support."""

    model: EffectsModel
    reason: Literal[
        "screening_design", "supports_two_factor_interactions", "supports_full_quadratic"
    ]


@choice_bearing("AnalysisPlanRead.effects_factor_coding_suggestions")
class EffectsFactorCodingSuggestion(ClosedStrict):
    """A numeric factor and the coding the design rule would give it."""

    factor_id: Annotated[UUID, NotAChoice("Identifies the factor for the suggestion.")]
    name: Annotated[str, NotAChoice("Labels the factor for the suggestion.")]
    coding: FactorCoding | None


@choice_bearing()
class AnalysisPlanFactorOption(ClosedStrict):
    """An active design factor available for plan declarations."""

    id: Annotated[UUID, NotAChoice("Identifies an available factor.")]
    name: Annotated[str, NotAChoice("Labels an available factor.")]


@choice_bearing()
class EquivalenceFactorOption(AnalysisPlanFactorOption):
    """A factor and its non-center planned levels for target authoring."""

    levels: Annotated[list[str], NotAChoice("Lists planned levels available for target authoring.")]


@choice_bearing()
class AnalysisPlanResponseOption(ClosedStrict):
    """Response metadata for limits and equivalence targets in an analysis plan."""

    id: Annotated[UUID, NotAChoice("Identifies the response used in plan declarations.")]
    label: Annotated[str, NotAChoice("Labels the response used in plan declarations.")]
    scale: Annotated[Literal["raw", "log"], NotAChoice("Echoes the response's declared scale.")]
    retired: Annotated[bool, NotAChoice("Reports whether the response was retired.")]
    unit_symbol: Annotated[str | None, NotAChoice("Shows the current response's output unit.")]


class AnalysisPlanRead(OffsetPage):
    """Current pin, outstanding declarations and a newest-first revision page."""

    current: AnalysisPlanRevisionRead | None
    current_convention_version: int
    missing_declarations: list[Literal["primary_question"]]
    effects_model_suggestion: EffectsModelSuggestion | None
    effects_factor_coding_suggestions: list[EffectsFactorCodingSuggestion]
    model_factors: list[AnalysisPlanFactorOption]
    equivalence_factors: list[EquivalenceFactorOption]
    response_options: list[AnalysisPlanResponseOption]
    revisions: list[AnalysisPlanRevisionRead]

    paging_after = "revisions"
