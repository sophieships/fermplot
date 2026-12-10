"""Frozen input resolution for balance previews and retained manifests."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue

from app.schemas.analysis_choice_records import ChoiceRecord
from app.schemas.analysis_conventions import AnalysisConventionsV1
from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity
from app.schemas.balance_specs import ScientificSpecV2
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import ClosedStrict, Digest, ResponseModel, Revision
from app.schemas.retained_balance_results import RetainedBalanceResult
from app.schemas.retained_inputs import (
    ResolverReason,
    RetainedAccounting,
    RetainedPlanIdentity,
    RetainedUnit,
    RetainedWindow,
    ScalarOutcomeReason,
    ScalarSourceEvidence,
)
from app.schemas.run_gas import RunGasSourceDeclare
from app.schemas.series import AcquisitionRead


class RetainedRepeatReading(ClosedStrict):
    """One reading used to compare or pool assay repeats."""

    assay_result_id: UUID
    sample_code: str
    aliquot: str | None
    injection: str | None
    value: float


class RetainedRepeatGroup(ClosedStrict):
    """One pooled assay point and all its contributing readings."""

    time_hours: float
    value: float
    readings: tuple[RetainedRepeatReading, ...]


class RetainedRepeatDisagreement(ClosedStrict):
    """A repeat group whose relative spread exceeded its applicable threshold."""

    time_hours: float
    level: Literal["injections", "aliquots", "samples"]
    relative_spread: str | None
    withheld: bool
    readings: tuple[RetainedRepeatReading, ...]


class RetainedBalanceAccounting(RetainedAccounting):
    """Balance input buckets with pooled times and their contributing readings."""

    pooled_groups: int = Field(ge=0)
    pooled_readings: int = Field(ge=0)


class BalanceInputSnapshot(ClosedStrict):
    """The acquisition, conversion and accounting for one input key."""

    plan: RetainedPlanIdentity
    metric: dict[str, JsonValue]
    basis_unit_id: UUID
    conversion_factor: str | None
    acquisition: AcquisitionRead | None
    acquisition_reason: ScalarOutcomeReason
    eligible_acquisition_count: int
    output_unit_reason: ScalarOutcomeReason
    window: RetainedWindow
    harvest: RetainedWindow | None = Field(default=None, exclude_if=lambda value: value is None)
    clock_alignment: dict[str, JsonValue] | None
    selected_count: int
    resolver_exclusions: dict[ResolverReason, int]
    accounting: RetainedBalanceAccounting | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    repeat_groups: tuple[RetainedRepeatGroup, ...] = ()
    repeat_disagreements: tuple[RetainedRepeatDisagreement, ...] = ()
    reason: ScalarOutcomeReason = None
    repeated_time_hours: float | None = None


class RunFactRefusal(ClosedStrict):
    """A run fact that prevents a balance, with the evidence locating it."""

    reason: str
    role: str
    message: str | None = Field(default=None, exclude_if=lambda value: value is None)
    time_hours: float | None = None
    sources: tuple[str, ...] = ()
    clock_alignments: dict[UUID, dict[str, JsonValue]] = Field(default_factory=dict)


class BalanceSnapshotContext(ClosedStrict, ResponseModel):
    """Detached balance input evidence taken in a single read snapshot."""

    schema_version: Annotated[Literal[2], NotAChoice("Identifies the snapshot format.")] = 2
    workspace_id: UUID
    run_id: UUID
    run_revision: Revision
    run_origin_ts_utc: datetime | None
    run_origin_kind: Literal["declared", "derived"] | None
    catalogue_fingerprint: Digest
    catalogue_epoch: int
    spec: ScientificSpecV2
    spec_version_id: UUID | None
    units: tuple[RetainedUnit, ...]
    inputs: dict[str, BalanceInputSnapshot]
    run_facts: dict[str, JsonValue]
    run_gas_source: RunGasSourceDeclare | None
    run_fact_inputs: dict[str, UUID]
    run_fact_refusal: RunFactRefusal | None
    metric_identities: dict[UUID, MetricIdentity]
    species_identities: dict[str, SpeciesIdentity]
    convention_version: int
    convention: AnalysisConventionsV1
    convention_digest: Digest
    selected_count: int = Field(ge=0, le=25_000_000)
    runtime_python: str
    runtime_implementation: str
    resolver_implementation_digest: Digest


class BalanceManifestContext(BalanceSnapshotContext):
    """The retained balance snapshot and the storage reservation that funded its chunks."""

    reservation_id: UUID
    choices: list[ChoiceRecord] | None = Field(default=None, exclude_if=lambda value: value is None)


class BalanceResponsePreview(ClosedStrict, ResponseModel):
    """Resolved balance inputs with the result of evaluating them."""

    kind: Literal["balance_response_preview"] = "balance_response_preview"
    committed: Literal[False] = False
    snapshot: BalanceSnapshotContext
    sources: tuple[ScalarSourceEvidence, ...] = Field(max_length=1024)
    result: RetainedBalanceResult
