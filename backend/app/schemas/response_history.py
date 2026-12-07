"""Bounded immutable response outcomes and exact scientific field differences."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, JsonValue

from app.core.listing import OffsetPaging
from app.schemas.analysis_choice_records import ChoiceRecord
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.common import ClosedStrict, Digest, Revision
from app.schemas.prepared_study import FreshnessReason
from app.schemas.rate_interval import RateInterval
from app.schemas.retained_balance import BalanceInputSnapshot
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.retained_inputs import (
    ResolverReason,
    ResponseValueChange,
    RetainedRateContext,
    RetainedScalarResult,
    RetainedUnit,
    RetainedWindow,
)
from app.schemas.scientific_specs import ScientificSpecV1
from app.schemas.series import AcquisitionRead
from app.services.scientific_methods import ReasonCode


class ResponseInputEvidence(ClosedStrict):
    """Content identity of ordered retained input records, independent of storage paths."""

    digest: Digest
    observation_count: int = Field(ge=0)
    provenance_count: int = Field(ge=0)


class ResponseHistoryScience(ClosedStrict):
    """Scientific outcome and consumed evidence, independent of execution bookkeeping."""

    spec: ScientificSpecV1
    input_evidence: ResponseInputEvidence
    scalar: RetainedScalarResult
    choices: list[ChoiceRecord] | None = Field(default=None, exclude_if=lambda v: v is None)
    output_unit: RetainedUnit | None
    rate: RetainedRateContext | None = Field(default=None, exclude_if=lambda v: v is None)
    units: list[RetainedUnit]
    metric_id: UUID
    metric_name: str
    acquisition: AcquisitionRead | None
    acquisition_reason: ReasonCode | None
    eligible_acquisition_count: int = Field(ge=0)
    output_unit_reason: ReasonCode | None
    window: RetainedWindow
    selected_count: int = Field(ge=0, le=25_000_000)
    resolver_exclusions: dict[ResolverReason, int]
    run_origin_ts_utc: datetime | None
    run_origin_kind: Literal["declared", "derived"] | None


class ResponseHistoryBalanceScience(ClosedStrict):
    """A retained balance with its per-input resolution and analysis conventions."""

    spec: ScientificSpecV2
    input_evidence: ResponseInputEvidence
    scalar: RetainedBalanceResult
    choices: list[ChoiceRecord] | None = Field(default=None, exclude_if=lambda v: v is None)
    units: tuple[RetainedUnit, ...]
    inputs: dict[str, BalanceInputSnapshot]
    convention_version: int
    convention_digest: Digest
    selected_count: int = Field(ge=0, le=25_000_000)
    run_origin_ts_utc: datetime | None
    run_origin_kind: Literal["declared", "derived"] | None


class ResponseHistoryDependencies(ClosedStrict):
    """Frozen data, catalogue, approval and implementation generations of one execution."""

    run_data_revision: Revision
    catalogue_epoch: Revision
    plan_registration_id: UUID
    plan_digest: Digest
    evaluator_implementation_digest: Digest
    resolver_implementation_digest: Digest


class ResponseHistoryMetadata(ClosedStrict):
    """Runtime evidence that cannot alone establish a scientific result change."""

    runtime_python: str
    runtime_implementation: str
    release: str | None


class ResponsePublication(ClosedStrict):
    """The result a cell's pointer names, stale for the reasons the study matrix gives."""

    freshness_reasons: list[FreshnessReason]


class ResponseHistoryEntry(ClosedStrict):
    """One retained execution with immutable lineage, and its publication if the cell names it."""

    job_id: UUID
    spec_version_id: UUID
    analysis_run_id: UUID
    analysis_result_id: UUID
    input_manifest_id: UUID
    created_at: datetime
    publication: ResponsePublication | None
    value_change: ResponseValueChange | None = Field(default=None, exclude_if=lambda v: v is None)
    science: ResponseHistoryScience | ResponseHistoryBalanceScience
    rate_interval: RateInterval | None = Field(default=None, exclude_if=lambda v: v is None)
    dependencies: ResponseHistoryDependencies
    metadata: ResponseHistoryMetadata


class ResponseHistoryPage(OffsetPaging, ClosedStrict):
    """A bounded page of immutable result evidence for one response and run."""

    paging_after = "entries"
    experiment_id: UUID
    response_id: UUID
    run_id: UUID
    entries: list[ResponseHistoryEntry]
    unavailable_reason: Literal["method_not_runnable"] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)


class ResponseFieldChange(ClosedStrict):
    """An exact before/after value at one JSON Pointer in the retained evidence."""

    path: str
    before: JsonValue
    after: JsonValue


class ResponseHistoryDiff(ClosedStrict):
    """Two complete outcomes and their scientific differences, with metadata separate."""

    experiment_id: UUID
    response_id: UUID
    run_id: UUID
    before: ResponseHistoryEntry
    after: ResponseHistoryEntry
    scientific_changed: bool
    scientific_changes: list[ResponseFieldChange]
    metadata_changes: list[ResponseFieldChange]
