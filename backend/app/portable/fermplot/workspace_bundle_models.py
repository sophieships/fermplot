"""Portable Pydantic v2 models and dynamic JSON schemas for Workspace Bundle v1."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

from .closure_receipt import ClosureLedger, Digest

WORKSPACE_BUNDLE_FORMAT = "fermplot-workspace-bundle"
WORKSPACE_BUNDLE_FORMAT_VERSION = 1
RUN_BUNDLE_FORMAT_VERSION = 4
WORKSPACE_BUNDLE_MAX_BYTES = 256 * 1024 * 1024
WorkspaceExportScope = Literal["full", "scientific"]

MANIFEST_MEMBER = "manifest.json"
WORKSPACE_MEMBER = "workspace.json"
AUDIT_MEMBER = "audit.jsonl"

SERIES_HEADER = (
    "series_key",
    "variable_code",
    "variable_display_name",
    "unit",
    "acquisition_id",
    "series_id",
    "data_source_id",
    "column_name",
    "series_descriptor",
)
TIMESERIES_HEADER = (
    "series_key",
    "variable_code",
    "unit",
    "time_hours",
    "value",
    "quality",
    "source_row_index",
    "ineligibility_reason",
    "reading_notes",
)
ASSAYS_HEADER = (
    "sample_code",
    "sample_time_hours",
    "sample_ts_utc",
    "metric_code",
    "metric_display_name",
    "unit",
    "value",
    "quality",
    "method",
    "dilution_factor",
    "acquisition_id",
    "series_id",
    "series_descriptor",
    "observation_origin",
    "ineligibility_reason",
    "reported_unit",
    "reported_value",
    "censoring",
    "sample_volume_ml",
    "withdrawal_kind",
    "kind_origin",
)
EVENTS_HEADER = (
    "id",
    "event_type",
    "event_ts_utc",
    "event_ts_raw",
    "time_source",
    "timezone",
    "description",
    "created_at",
    "created_by",
    "event_kind",
    "kind_origin",
    "trigger",
)
PHASES_HEADER = (
    "id",
    "phase_type",
    "start_event_id",
    "end_event_id",
    "start_ts_utc",
    "end_ts_utc",
    "start_time_hours",
    "end_time_hours",
    "description",
)

CSV_MEMBER_HEADERS: dict[str, tuple[str, ...]] = {
    "series.csv": SERIES_HEADER,
    "timeseries.csv": TIMESERIES_HEADER,
    "assays.csv": ASSAYS_HEADER,
    "events.csv": EVENTS_HEADER,
    "phases.csv": PHASES_HEADER,
}
REQUIRED_RUN_MEMBERS: tuple[str, ...] = (
    "run.json",
    "curation_actions.json",
    "series.csv",
    "timeseries.csv",
    "assays.csv",
    "events.csv",
    "phases.csv",
    "declarations.json",
    "retained_results.json",
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkspaceBundleMember(_StrictModel):
    """Integrity entry for one non-manifest file in the workspace bundle."""

    path: str
    sha256: Digest
    bytes: NonNegativeInt


class WorkspaceBundleOmittedSource(_StrictModel):
    """Source upload referenced by a run that could not be embedded in the archive."""

    run_id: UUID
    data_source_id: UUID
    filename: str
    source_type: str
    reason: str
    sheet: str | None = None
    source_profile: dict[str, Any] | None = None


class WorkspaceBundleWorkspaceRef(_StrictModel):
    """Identity of the exported workspace."""

    id: UUID
    name: str


class WorkspaceBundleCounts(_StrictModel):
    """Top-level record counts recorded in the bundle manifest."""

    experiments: NonNegativeInt
    runs: NonNegativeInt
    vessels: NonNegativeInt
    sources: NonNegativeInt
    omitted_sources: NonNegativeInt
    audit_events: NonNegativeInt


class WorkspaceBundleManifest(_StrictModel):
    """Root manifest covering every other member of a Workspace Bundle v1 ZIP."""

    bundle_format: Literal["fermplot-workspace-bundle"] = WORKSPACE_BUNDLE_FORMAT
    bundle_format_version: Literal[1] = WORKSPACE_BUNDLE_FORMAT_VERSION
    run_bundle_format_version: Literal[4] = RUN_BUNDLE_FORMAT_VERSION
    export_scope: WorkspaceExportScope = "full"
    generated_at: datetime
    catalog_fingerprint: str
    workspace: WorkspaceBundleWorkspaceRef
    counts: WorkspaceBundleCounts
    schemas: list[str]
    members: list[WorkspaceBundleMember]
    omitted_sources: list[WorkspaceBundleOmittedSource] = Field(default_factory=list)


class CatalogUnitRecord(_StrictModel):
    """Self-describing global unit referenced by exported workspace data."""

    id: UUID
    symbol: str
    name: str
    unit_type: str
    base_unit_id: UUID | None = None
    conversion_factor_exact: str | None = None
    conversion_offset_exact: str | None = None


class CatalogMeasurementTypeRecord(_StrictModel):
    """Self-describing global metric definition referenced by exported workspace data."""

    id: UUID
    code: str
    name: str
    description: str | None = None
    default_unit_id: UUID | None = None
    data_type: str
    method: str | None = None
    basis: str | None = None
    wavelength: float | None = None
    assay_type: str | None = None
    is_timeseries: bool
    measurement_category: str | None = None
    analysis_role: str | None = None
    quantity_kind: str | None = None
    species: str | None = None
    reported_as: str | None = None
    current_version: int


class WorkspaceCatalogSnapshot(_StrictModel):
    """Referenced global catalog entries needed to interpret exported values offline."""

    measurement_types: list[CatalogMeasurementTypeRecord] = Field(default_factory=list)
    units: list[CatalogUnitRecord] = Field(default_factory=list)


class VesselRecord(_StrictModel):
    """Workspace-owned bioreactor vessel metadata."""

    id: UUID
    name: str
    total_volume_l: float
    tank_diameter_m: float
    impeller_type: str
    impeller_count: int
    impeller_diameter_m: float
    power_number: float | None = None
    power_number_origin: str | None = None
    power_number_reference: str | None = None
    baffle_count: int
    sparger_type: str
    max_airflow_l_min: float | None = None
    max_agitation_rpm: float | None = None
    max_head_pressure_kpa: float | None = None
    record_revision: int
    created_at: datetime


class WorkspaceInfo(_StrictModel):
    """Workspace record exported in ``workspace.json``."""

    id: UUID
    slug: str
    name: str
    status: str
    dataset_citation: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class WorkspaceMeta(_StrictModel):
    """Contents of ``workspace.json``."""

    workspace: WorkspaceInfo
    vessels: list[VesselRecord] = Field(default_factory=list)
    catalog: WorkspaceCatalogSnapshot = Field(default_factory=WorkspaceCatalogSnapshot)


class ExperimentBundleRecord(_StrictModel):
    """Contents of ``experiments/<experiment_id>/experiment.json``."""

    id: UUID
    workspace_id: UUID
    name: str
    description: str | None = None
    objective: str | None = None
    status: str
    experiment_type: str
    program: str | None = None
    predecessor_id: UUID | None = None
    record_revision: int
    context_revision: int
    started_at: datetime | None = None
    completed_at: datetime | None = None
    archived_at: datetime | None = None
    archived_from_status: str | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime
    factors: list[dict[str, Any]] = Field(default_factory=list)
    factor_versions: list[dict[str, Any]] = Field(default_factory=list)
    design_units: list[dict[str, Any]] = Field(default_factory=list)
    unit_bindings: list[dict[str, Any]] = Field(default_factory=list)
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    reference_runs: list[dict[str, Any]] = Field(default_factory=list)
    analysis_plans: list[dict[str, Any]] = Field(default_factory=list)
    completion_snapshots: list[dict[str, Any]] = Field(default_factory=list)
    response_definitions: list[dict[str, Any]] = Field(default_factory=list)
    response_spec_versions: list[dict[str, Any]] = Field(default_factory=list)
    response_results: list[dict[str, Any]] = Field(default_factory=list)


class RunDeclarationsRecord(_StrictModel):
    """Contents of ``runs/<run_id>/declarations.json``."""

    run_id: UUID
    operation_mode: str | None = None
    operation_mode_origin: dict[str, Any] | None = None
    ph_calibration_buffers: list[str] | None = None
    do_calibration: dict[str, Any] | None = None
    calibrations: list[dict[str, Any]] = Field(default_factory=list)
    gas_source: dict[str, Any] | None = None
    opening_amounts: list[dict[str, Any]] = Field(default_factory=list)
    solutions: list[dict[str, Any]] = Field(default_factory=list)
    volume_source: dict[str, Any] | None = None


class RunClosureReceiptRecord(_StrictModel):
    """Portable elemental closure receipt attached to a retained balance result."""

    analysis_run_id: UUID
    analysis_result_id: UUID
    ledger_digest: Digest
    ledger: ClosureLedger


class RunRetainedResultsRecord(_StrictModel):
    """Contents of ``runs/<run_id>/retained_results.json``."""

    run_id: UUID
    analysis_runs: list[dict[str, Any]] = Field(default_factory=list)
    closure_receipts: list[RunClosureReceiptRecord] = Field(default_factory=list)
    reprocessing_lineage: list[dict[str, Any]] = Field(default_factory=list)


WORKSPACE_BUNDLE_SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "schemas/manifest.schema.json": WorkspaceBundleManifest,
    "schemas/workspace.schema.json": WorkspaceMeta,
    "schemas/experiment.schema.json": ExperimentBundleRecord,
    "schemas/run-declarations.schema.json": RunDeclarationsRecord,
    "schemas/run-retained-results.schema.json": RunRetainedResultsRecord,
}


def bundle_json_schemas() -> dict[str, dict[str, Any]]:
    """Generate JSON Schema documents dynamically from the portable Pydantic models."""
    return {
        member: model.model_json_schema()
        for member, model in WORKSPACE_BUNDLE_SCHEMA_MODELS.items()
    }


class WorkspaceBundleReport(_StrictModel):
    """Offline verification report returned by ``verify_workspace_bundle``."""

    ok: bool
    bundle_format: str | None = None
    bundle_format_version: int | None = None
    run_bundle_format_version: int | None = None
    export_scope: WorkspaceExportScope | None = None
    workspace_id: str | None = None
    workspace_name: str | None = None
    member_count: int = 0
    total_bytes: int = 0
    verified_members: int = 0
    errors: list[str] = Field(default_factory=list)
