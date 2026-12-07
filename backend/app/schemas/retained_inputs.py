"""Closed portable records and manifests for retained scalar computation and replay."""

from __future__ import annotations

import math
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, JsonValue, field_validator, model_validator

from app.core.quality import MeasurementQuality
from app.schemas.analysis_choice_records import ChoiceRecord
from app.schemas.catalogue_readiness import (
    ConversionExpectation,
    PilotMetricApproval,
    RateApproval,
    RateUnitPin,
)
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import Closed, ClosedStrict, Digest, FiniteFloat, ResponseModel, Revision
from app.schemas.scientific_specs import (
    ScalarMethodName,
    ScientificSpecV1,
    TiterBasis,
    TiterPartner,
    evaluator_input_basis,
)
from app.schemas.series import AcquisitionRead, ObservationOrigin
from app.services.scientific_methods import Outcome, ReasonCode, ScalarResult

ScalarOutcomeReason = ReasonCode | None
ValueChangeCause = Literal["release", "catalogue", "plan", "data"]


class ResponseValueChange(Closed):
    """The before and after outcomes and the input pins that changed between them."""

    previous_outcome: Outcome | Literal["bounded"]
    previous_value: FiniteFloat | None
    previous_reason: str | None
    new_outcome: Outcome | Literal["bounded"]
    new_value: FiniteFloat | None
    new_reason: str | None
    causes: list[ValueChangeCause] = Field(min_length=1)
    created_at: datetime


ResolverReason = Literal[
    "acquisition_unresolved",
    "metric_identity_unresolved",
    "observation_withheld",
    "evidence_unresolved",
    "unit_provenance_missing",
    "metric_lineage_mismatch",
    "unit_lineage_mismatch",
    "mapping_unconfirmed",
    "reported_unit_unresolved",
    "reported_unit_incompatible",
    "reported_unit_missing",
    "canonical_unit_missing",
    "source_unit_assumed",
    "unit_evidence_unreviewed",
    "gas_flow_unchecked",
    "source_unit_not_approved",
    "log_unit_incompatible",
    "canonical_unit_mismatch",
    "retained_source_unavailable",
    "projection_alias",
    "acquisition_not_selected",
    "context_unconsumed",
    "observation_origin_unresolved",
    "result_censored",
]


class _RetainedModel(ClosedStrict):
    """Require integer schema versions in immutable retained evidence."""

    @field_validator("schema_version", mode="before", check_fields=False)
    @classmethod
    def _integer_version(cls, value: object) -> int:
        if type(value) is not int:
            raise ValueError("schema_version must be an integer")
        return value


class RetainedNumber(_RetainedModel):
    """An exact binary64 value or an explicit absent/non-finite storage marker."""

    kind: Literal["finite", "null", "nan", "positive_infinity", "negative_infinity", "overflow"]
    hexadecimal: str | None = None

    @model_validator(mode="after")
    def _exact_number(self) -> Self:
        if self.kind == "finite":
            hexadecimal = self._finite_hexadecimal()
            value = float.fromhex(hexadecimal)
            if not math.isfinite(value) or value.hex() != hexadecimal:
                raise ValueError("retained finite numbers require canonical binary64 hexadecimal")
        elif self.hexadecimal is not None:
            raise ValueError("storage markers cannot carry a finite value")
        return self

    def _finite_hexadecimal(self) -> str:
        hexadecimal = self.hexadecimal
        if hexadecimal is None or len(hexadecimal) > 32:
            raise ValueError("finite retained numbers require bounded hexadecimal values")
        return hexadecimal

    @classmethod
    def encode(cls, value: float | None) -> RetainedNumber:
        """Preserve exact finite values, negative zero and missing/non-finite markers."""
        if value is None:
            return cls(kind="null")
        if isinstance(value, bool):
            raise ValueError("booleans are not scientific numbers")
        if math.isnan(value):
            return cls(kind="nan")
        if math.isinf(value):
            return cls(kind="positive_infinity" if value > 0 else "negative_infinity")
        return cls(kind="finite", hexadecimal=float(value).hex())

    def decode(self) -> float | None:
        """Reconstruct the exact retained binary64 value without decimal conversion."""
        if self.kind == "finite":
            return float.fromhex(self._finite_hexadecimal())
        return {
            "null": None,
            "nan": math.nan,
            "positive_infinity": math.inf,
            "negative_infinity": -math.inf,
            "overflow": math.inf,
        }[self.kind]


class RetainedObservation(_RetainedModel):
    """One complete selected-domain observation, including primary exclusion evidence.

    A measured observation is identified by its ingestion job and its source-cell origin;
    an assay observation also by its assay result.
    """

    schema_version: Literal[2] = 2
    kind: Literal["observation"] = "observation"
    assay_result_id: UUID | None
    acquisition_id: UUID | None
    origin: ObservationOrigin | None
    reported_value: RetainedNumber
    normalized_value: RetainedNumber
    canonical_value: RetainedNumber
    output_value: RetainedNumber | None = Field(
        description="Null means resolver-excluded; a retained null marker means a missing value."
    )
    native_time_hours: RetainedNumber
    evaluation_time_hours: RetainedNumber
    timestamp_utc: datetime | None
    quality: MeasurementQuality
    nonnumeric_kind: Literal["text", "json", "binary"] | None
    value_text: str | None
    exclusion: ResolverReason | None
    metric_mapping_id: UUID | None
    sample_id: UUID | None
    assay_method: str | None
    ingestion_job_id: UUID | None
    data_source_id: UUID | None
    metric_version: int | None
    source_unit_id: UUID | None
    canonical_unit_id: UUID | None
    unit_resolution: str | None
    unit_evidence: dict[str, JsonValue] | None
    unit_review: dict[str, JsonValue] | None
    titer_partner: TiterPartner | None = Field(default=None, exclude_if=lambda value: value is None)
    input_key: str | None = Field(default=None, exclude_if=lambda v: v is None)
    sample_code: str | None = Field(default=None, exclude_if=lambda v: v is None)
    censoring: Literal["left"] | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _output_requires_resolution(self) -> Self:
        if (self.exclusion is None) != (self.output_value is not None):
            raise ValueError("only resolver-admitted observations carry an evaluated output value")
        return self


class RetainedProvenance(_RetainedModel):
    """A bounded captured source, curation or manual evidence record."""

    schema_version: Literal[1] = 1
    kind: Literal["provenance"] = "provenance"
    category: Literal["source", "curation", "acquisition", "normalization_mapping"]
    identity: UUID
    facts: dict[str, JsonValue]


class RetainedChunkReference(_RetainedModel):
    """A registered immutable blob in contiguous manifest order."""

    ordinal: int = Field(ge=0, lt=512)
    blob_id: UUID
    storage_key: str
    sha256: Digest
    byte_length: int = Field(gt=0, le=4 * 1024**2)
    record_count: int = Field(gt=0, le=25_000_000)
    kind: Literal["observations", "provenance"]


class RetainedSourceReference(_RetainedModel):
    """A verified original upload or synthetic truth artifact in the private root."""

    data_source_id: UUID
    uploaded_file_id: UUID
    role: Literal["original_upload", "synthetic_truth"]
    original_storage_key: str
    storage_key: str
    sha256: Digest
    byte_length: int = Field(ge=0)
    provenance_chunk_ordinal: int = Field(ge=0, lt=512)


class RetainedWindow(_RetainedModel, ResponseModel):
    """The window actually applied: its kind, its coordinates or its unresolved reason."""

    kind: Literal["all", "interval", "phase", "event", "event_span", "unresolved"]
    instance_id: UUID | None = None
    start_hours: FiniteFloat | None = None
    end_hours: FiniteFloat | None = None
    event_hours: FiniteFloat | None = None
    reason: ReasonCode | None = None
    evidence: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _closed_resolution(self) -> Self:
        values = (self.instance_id, self.start_hours, self.end_hours, self.event_hours, self.reason)
        if self.kind == "all" and any(value is not None for value in values):
            raise ValueError("an unbounded window has no coordinates and no resolved instance")
        if self.kind in {"interval", "event_span"} and (
            self.start_hours is None
            or self.end_hours is None
            or self.instance_id is not None
            or self.event_hours is not None
            or self.reason is not None
            or self.start_hours > self.end_hours
        ):
            raise ValueError("interval and event span windows require ordered native bounds")
        if self.kind == "unresolved" and (
            self.reason is None or any(value is not None for value in values[:-1])
        ):
            raise ValueError("unresolved windows retain their reason without invented coordinates")
        if self.kind == "phase" and (
            self.instance_id is None
            or self.start_hours is None
            or self.end_hours is None
            or self.event_hours is not None
            or self.reason is not None
            or self.start_hours > self.end_hours
        ):
            raise ValueError("resolved phases require one finite closed interval")
        if self.kind == "event" and (
            self.instance_id is None
            or self.event_hours is None
            or self.start_hours is not None
            or self.end_hours is not None
            or self.reason is not None
        ):
            raise ValueError("resolved events require one finite instant")
        return self


class RetainedUnit(_RetainedModel):
    """Exact catalogue chain facts consumed by approval or output conversion."""

    id: UUID
    symbol: str
    base_unit_id: UUID | None
    factor_numerator: int | None
    factor_denominator: int | None
    offset_numerator: int | None
    offset_denominator: int | None


class ConsumedApprovalV1(ClosedStrict):
    """An approval as retained before approvals named ``absent_unit``."""

    metric_id: UUID
    canonical_unit_id: UUID | None
    dimensionless: bool
    source_unit_ids: list[UUID]
    rationale: str
    conversions: list[ConversionExpectation]
    rate_approvals: list[RateApproval] | None = Field(default=None, exclude_if=lambda v: v is None)


class RetainedPlanIdentity(_RetainedModel):
    """Trusted operator approval identity, never a client-supplied authority grant.

    Version 1 retains a ``ConsumedApprovalV1``; version 2 a ``PilotMetricApproval``.
    """

    schema_version: Literal[1, 2]
    plan_digest: Digest
    catalogue_digest: Digest
    reviewer: str
    reviewed_at: datetime
    consumed_approval: PilotMetricApproval | ConsumedApprovalV1


class RetainedAccounting(_RetainedModel):
    """Each evaluator-consumed observation occupies exactly one primary bucket."""

    quality_excluded: int = Field(ge=0)
    missing_value: int = Field(ge=0)
    untimed: int = Field(ge=0)
    outside_window: int = Field(ge=0)
    non_finite: int = Field(ge=0)
    included: int = Field(ge=0)
    nonpositive: int | None = Field(default=None, ge=0, exclude_if=lambda v: v is None)


class RetainedRateFitV1(_RetainedModel):
    """Fit evidence as retained by evaluator version 1, before slope uncertainty."""

    n: Annotated[int, NotAChoice("Counts included observations.")] = Field(ge=0)
    r_squared: Annotated[FiniteFloat | None, NotAChoice("Reports fit determination.")] = Field(
        ge=0, le=1
    )
    r_squared_reason: Annotated[
        Literal["constant_response", "fit_unavailable"] | None,
        NotAChoice("Explains an undefined determination."),
    ]
    actual_start_hours: Annotated[FiniteFloat | None, NotAChoice("Reports the first fit time.")]
    actual_end_hours: Annotated[FiniteFloat | None, NotAChoice("Reports the last fit time.")]

    @model_validator(mode="after")
    def _consistent_fit(self) -> Self:
        if (self.r_squared is None) != (self.r_squared_reason is not None):
            raise ValueError("R squared requires a value or its explicit undefined reason")
        if self.n == 0:
            if self.actual_start_hours is not None or self.actual_end_hours is not None:
                raise ValueError("An empty fit has no included time bounds")
        elif (
            self.actual_start_hours is None
            or self.actual_end_hours is None
            or self.actual_start_hours > self.actual_end_hours
        ):
            raise ValueError("A consumed fit retains ordered actual time bounds")
        return self


class RetainedRateFit(RetainedRateFitV1):
    """Full-resolution fit cardinality, bounds, determination and slope uncertainty.

    The 95% interval is not retained: ``schemas/rate_interval.py`` derives it on read.
    """

    standard_error: Annotated[FiniteFloat | None, NotAChoice("Reports fitted slope error.")] = (
        Field(ge=0)
    )
    degrees_of_freedom: Annotated[int | None, NotAChoice("Derived from fit cardinality.")] = Field(
        ge=1
    )
    residual_autocorrelation: Annotated[
        FiniteFloat | None, NotAChoice("Reports the computed residual autocorrelation.")
    ] = Field(ge=-1, le=1)
    standard_error_reason: Annotated[
        Literal["autocorrelated_residuals", "fit_unavailable"] | None,
        NotAChoice("Explains a withheld standard error."),
    ]

    @model_validator(mode="after")
    def _consistent_uncertainty(self) -> Self:
        if (self.standard_error is None) != (self.standard_error_reason is not None):
            raise ValueError("A standard error requires a value or its withheld reason")
        unavailable = self.standard_error_reason == "fit_unavailable"
        if unavailable != (self.degrees_of_freedom is None) or (
            self.degrees_of_freedom is not None and self.degrees_of_freedom != self.n - 2
        ):
            raise ValueError("Degrees of freedom are n - 2 for an available fit")
        if self.residual_autocorrelation is None and (
            self.standard_error_reason == "autocorrelated_residuals"
            or (self.standard_error is not None and self.standard_error > 0)
        ):
            raise ValueError("Scattered residuals retain their autocorrelation")
        return self


class RetainedRateContext(_RetainedModel):
    """Frozen consumed result relation and reviewed fit/basis approval."""

    relation: RateUnitPin
    approval: RateApproval


class RetainedScalarResult(_RetainedModel, ResponseModel):
    """The scalar evaluator outcome stored in existing AnalysisResult history."""

    run_id: UUID
    method: ScalarMethodName
    outcome: Outcome
    accounting: RetainedAccounting
    value: FiniteFloat | None = None
    reason: ScalarOutcomeReason = None
    origin_ids: tuple[str, ...] = Field(max_length=8)
    tie_count: int | None = Field(default=None, ge=0)
    time_hours: FiniteFloat | None = None
    event_time_hours: FiniteFloat | None = None
    distance_hours: FiniteFloat | None = None
    evaluator_version: Literal[1, 2, 3]
    titer_basis: TiterBasis | None = Field(default=None, exclude_if=lambda value: value is None)
    titer_partners: tuple[TiterPartner, ...] | None = Field(
        default=None, max_length=8, exclude_if=lambda value: value is None
    )
    implementation_digest: Digest
    fit: RetainedRateFit | RetainedRateFitV1 | None = Field(
        default=None, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _rate_evidence(self) -> Self:
        if self.fit is not None and (
            self.method != "rate:v1" or self.fit.n != self.accounting.included
        ):
            raise ValueError("Rate fit cardinality must equal included accounting")
        if self.fit is not None:
            current = isinstance(self.fit, RetainedRateFit)
            if current != (self.evaluator_version >= 2):
                raise ValueError("Rate fit evidence must match its evaluator version")
            if current and (self.outcome == Outcome.VALUE) == (
                self.fit.standard_error_reason == "fit_unavailable"
            ):
                raise ValueError("Only an unavailable fit withholds as fit_unavailable")
        return self

    @classmethod
    def from_result(cls, result: ScalarResult) -> RetainedScalarResult:
        """Freeze the evaluator's complete outcome without dropping accounting or origins."""
        return cls.model_validate(asdict(result))


class ScalarSnapshotContext(_RetainedModel, ResponseModel):
    """Detached scientific identities, interpretation and result from one input snapshot."""

    schema_version: Literal[1] = 1
    workspace_id: UUID
    run_id: UUID
    run_revision: Revision
    run_origin_ts_utc: datetime | None
    run_origin_kind: Literal["declared", "derived"] | None
    catalogue_fingerprint: Digest
    catalogue_epoch: int = Field(ge=0)
    plan: RetainedPlanIdentity
    spec: ScientificSpecV1
    rate: RetainedRateContext | None = Field(default=None, exclude_if=lambda v: v is None)
    metric: dict[str, JsonValue]
    units: tuple[RetainedUnit, ...]
    acquisition: AcquisitionRead | None
    acquisition_reason: ReasonCode | None
    eligible_acquisition_count: int = Field(ge=0)
    output_unit_reason: ReasonCode | None
    window: RetainedWindow
    selected_count: int = Field(ge=0, le=25_000_000)
    resolver_exclusions: dict[ResolverReason, Annotated[int, Field(ge=0)]]
    result: RetainedScalarResult
    choices: list[ChoiceRecord] | None = Field(default=None, exclude_if=lambda v: v is None)
    runtime_python: str
    runtime_implementation: str
    resolver_implementation_digest: Digest

    @model_validator(mode="after")
    def _correspondence(self) -> Self:
        current = isinstance(self.plan.consumed_approval, PilotMetricApproval)
        if current != (self.plan.schema_version == 2):
            raise ValueError("The consumed approval must match the plan identity version")
        if self.spec.calculation.method != "rate:v1":
            if self.rate is not None:
                raise ValueError("Only rate contexts carry a rate relationship")
            return self
        if self.rate is None:
            raise ValueError("Rate contexts require frozen relation and approval")
        rate = self.rate.approval
        relation = self.rate.relation
        basis = evaluator_input_basis(self.spec)
        numerator = basis.unit_id if rate.fit == "linear" else None
        if (
            rate.input_basis != basis
            or rate.fit != self.spec.calculation.parameters.fit
            or rate.output_unit_id != self.spec.output.unit_id
            or relation.output_unit_id != rate.output_unit_id
            or relation.numerator_unit_id != numerator
            or rate not in (self.plan.consumed_approval.rate_approvals or ())
        ):
            raise ValueError("Frozen rate facts must match the spec and consumed approval")
        return self


class RetainedManifestContext(ScalarSnapshotContext):
    """Everything needed to reconstruct one retained scalar without current product data."""

    reservation_id: UUID


class ScalarSourceEvidence(_RetainedModel):
    """The real source artifact identities and checksums verified during preparation."""

    data_source_id: UUID
    uploaded_file_id: UUID
    role: Literal["original_upload", "synthetic_truth"]
    sha256: Digest
    byte_length: int = Field(ge=0)
