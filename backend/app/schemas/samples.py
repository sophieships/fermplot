"""Schemas for sample and offline assay read/write APIs."""

from datetime import datetime
from typing import Annotated, Any, Literal, Optional
from uuid import UUID

from pydantic import MISSING, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.quality import ASSAY_QUALITY_BEFORE_RULES, MeasurementQuality
from app.core.withdrawal_kinds import WithdrawalKind
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import Closed, FiniteNumber, InstantText, ResponseModel, Revision
from app.schemas.sample_storage import StorageCondition
from app.schemas.series import ObservationOrigin, SeriesDescriptor


class EndpointReading(ResponseModel):
    """A numeric cell attached to a sample without a reported collection time."""

    sample_code: str
    data_source_id: UUID
    row_number: int
    field: str
    name: str
    value: FiniteNumber
    unit: str | None
    quality: MeasurementQuality


class WithdrawalKindDefaultOrigin(Closed):
    """The rule that supplied an unstated withdrawal kind."""

    kind: Literal["default_rule"]
    rule_id: str
    version: int


class WithdrawalKindPersonOrigin(Closed):
    """The actor and time of a withdrawal kind declaration."""

    kind: Literal["person"]
    actor: str
    at: datetime


class SampleRead(ResponseModel):
    """Run-scoped sample record with time and source provenance.

    ``volume_ml`` is the broth the sample removed from the vessel, ``None`` when not recorded.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    run_id: UUID
    data_source_id: Optional[UUID] = None
    sample_code: str = Field(..., min_length=1)
    sample_name: Optional[str] = None
    sample_time_hours: Optional[float] = None
    sample_ts_utc: Optional[datetime] = None
    sample_ts_raw: Optional[str] = None
    timezone: Optional[str] = None
    time_source: str = Field(..., min_length=1)
    source_type: Optional[str] = None
    run_event_id: Optional[UUID] = None
    phase_label: Optional[str] = None
    volume_ml: Optional[float] = None
    withdrawal_kind: WithdrawalKind
    kind_origin: Annotated[
        WithdrawalKindDefaultOrigin | WithdrawalKindPersonOrigin, Field(discriminator="kind")
    ]
    storage_condition: Annotated[
        StorageCondition | None, NotAChoice("Reports a sample storage fact.")
    ] = Field(default=None, exclude_if=lambda storage: storage is None)
    sample_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    created_at: datetime
    updated_at: datetime


class SampleCreateRequest(BaseModel):
    """Request body for one run-scoped sample; needs ``sample_time_hours`` or ``sample_ts_utc``.

    ``volume_ml`` is the broth the sample removed from the vessel, not the volume assayed.
    """

    sample_code: str = Field(..., min_length=1, max_length=100)
    sample_name: Optional[str] = Field(None, max_length=255)
    sample_time_hours: Optional[FiniteNumber] = None
    sample_ts_utc: Optional[InstantText] = None
    sample_ts_raw: Optional[str] = Field(None, max_length=100)
    timezone: Optional[str] = Field(None, max_length=64)
    time_source: str = Field(default="manual", min_length=1, max_length=20)
    source_type: Optional[str] = Field("manual", max_length=50)
    phase_label: Optional[str] = Field(None, max_length=100)
    volume_ml: Optional[FiniteNumber] = Field(None, gt=0)
    withdrawal_kind: WithdrawalKind | None = Field(
        default=None, exclude_if=lambda kind: kind is None
    )
    storage_condition: Annotated[
        StorageCondition | None, NotAChoice("Records a sample storage fact.")
    ] = Field(default=None, exclude_if=lambda storage: storage is None)
    metadata: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def _require_time_anchor(self) -> "SampleCreateRequest":
        if self.sample_time_hours is None and self.sample_ts_utc is None:
            raise ValueError("Provide sample_time_hours or sample_ts_utc")
        return self


class SampleListResponse(ResponseModel):
    """Paginated sample list for a run."""

    samples: list[SampleRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool
    next_cursor: Optional[UUID] = None


CanonicalStatus = Literal["converted", "canonical_unit_missing", "unconvertible", "no_value"]
"""Why a result does or does not carry a value in its analyte's canonical unit.

``canonical_unit_missing`` means the analyte defines no ``default_unit_id``, and run reads
withhold the result until it has one. ``no_value`` means the result is
not numeric. Neither is a failed conversion; ``unconvertible``
means one was expected and the stored value could not supply it, and only that is a
defect. A write refuses an unconvertible unit outright, so ``unconvertible`` describes
only rows written before revision ``unit_resolution_20260904_01``.
"""


class AssayResultRead(ResponseModel):
    """Offline assay result linked to sample and metric identity."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    sample_id: UUID
    run_id: UUID
    data_source_id: Optional[UUID] = None
    measurement_type_id: UUID
    metric_code: str = Field(..., min_length=1)
    metric_display_name: str = Field(..., min_length=1)
    measurement_type_version: Optional[int] = Field(default=None, ge=1)
    unit_id: Optional[UUID] = None
    unit_symbol: Optional[str] = None
    canonical_unit_id: Optional[UUID] = None
    canonical_unit_symbol: Optional[str] = None
    canonical_status: CanonicalStatus
    acquisition_id: UUID | None = None
    acquisition_source_segment_id: UUID | None = None
    observation_origin: ObservationOrigin | None = None
    descriptor: SeriesDescriptor | None = None
    value_numeric: Optional[float] = None
    censoring: Literal["left", "right"] | None = None
    canonical_value_numeric: Optional[float] = None
    value_text: Optional[str] = None
    value_json: Optional[dict[str, Any] | list[Any]] = None
    method: Optional[str] = None
    aliquot: str | None = None
    injection: str | None = None
    repeat_ordinal: int | None = Field(default=None, ge=1)
    preparation: Optional[str] = None
    dilution_factor: Optional[float] = None
    quality: MeasurementQuality
    validation_flags: Optional[list[dict[str, Any]]] = None
    result_metadata: Optional[dict[str, Any]] = Field(default=None, alias="metadata")
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _validate_canonical_pair(self) -> "AssayResultRead":
        if (self.canonical_value_numeric is None) != (self.canonical_unit_id is None):
            raise ValueError("canonical_value_numeric and canonical_unit_id are set together")
        if (self.canonical_status == "converted") != (self.canonical_value_numeric is not None):
            raise ValueError("canonical_status 'converted' requires a canonical value")
        return self


class AssayValue(BaseModel):
    """Exactly one reported assay value."""

    value_numeric: Optional[FiniteNumber] = None
    value_text: Optional[str] = None
    value_json: Optional[dict[str, Any] | list[Any]] = None

    @model_validator(mode="after")
    def _require_single_value(self) -> "AssayValue":
        if (
            sum(
                value is not None
                for value in (self.value_numeric, self.value_text, self.value_json)
            )
            != 1
        ):
            raise ValueError("Exactly one value field must be provided")
        return self


class AssayResultCreateRequest(AssayValue):
    """Request body for one offline assay result; exactly one value field and one unit selector."""

    measurement_type_code: str = Field(..., min_length=1)
    unit_id: Optional[UUID] = None
    unit_symbol: Optional[str] = Field(default=None, min_length=1)
    method: Optional[str] = None
    add_repeat: bool = Field(default=False, exclude_if=lambda value: not value)
    preparation: Optional[str] = None
    dilution_factor: Optional[FiniteNumber] = Field(None, gt=0)
    quality: MeasurementQuality = "good"
    note: Optional[str] = Field(default=None, min_length=1)
    metadata: Optional[dict[str, Any]] = None

    @model_validator(mode="after")
    def _require_single_unit(self) -> "AssayResultCreateRequest":
        if (self.unit_id is None) == (self.unit_symbol is None):
            raise ValueError("Provide exactly one of unit_id or unit_symbol")
        reserved = {"scientific_unit_evidence", "scientific_unit_review"}
        if self.metadata is not None and reserved & self.metadata.keys():
            raise ValueError("Scientific unit evidence is server-owned")
        if self.metadata is not None and ASSAY_QUALITY_BEFORE_RULES in self.metadata:
            raise ValueError("Assay quality rule evidence is server-owned")
        return self


class CorrectionRequest(BaseModel):
    """A scientist's reason for correcting a recorded observation."""

    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class SampleCorrectRequest(CorrectionRequest):
    """Correct the time anchor, withdrawal, or storage condition."""

    sample_time_hours: FiniteNumber | None = None
    sample_ts_utc: InstantText | None = None
    volume_ml: FiniteNumber | None = Field(default=None, gt=0)
    withdrawal_kind: WithdrawalKind | None = Field(
        default=None, exclude_if=lambda kind: kind is None
    )

    storage_condition: Annotated[
        StorageCondition | None | MISSING, NotAChoice("Revises or clears a sample storage fact.")
    ] = MISSING

    @model_validator(mode="after")
    def _require_correction(self) -> "SampleCorrectRequest":
        if self.storage_condition is MISSING and all(
            value is None
            for value in (
                self.sample_time_hours,
                self.sample_ts_utc,
                self.volume_ml,
                self.withdrawal_kind,
            )
        ):
            raise ValueError(
                "Provide a corrected time, withdrawal volume, withdrawal kind, or storage condition"
            )
        return self


class AssayResultCorrectRequest(AssayValue, CorrectionRequest):
    """Replace the reported value in the assay's recorded unit."""


class CorrectionRead(ResponseModel):
    """Evidence of one correction, in the order it was applied to the observation."""

    actor: str
    actor_principal_id: UUID
    reason: str
    corrected_at: datetime
    data_revision: Revision
    before: dict[str, Any]
    after: dict[str, Any]


class CorrectionHistoryRead(ResponseModel):
    """Correction evidence for one recorded observation."""

    observation_id: UUID
    corrections: list[CorrectionRead]


class AssayResultListResponse(ResponseModel):
    """Paginated assay result list."""

    assay_results: list[AssayResultRead]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)
    has_more: bool
    next_cursor: Optional[UUID] = None
