"""Typed JSON snapshots used by curation and audit records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import TypeAlias, TypedDict, cast
from uuid import UUID

import numpy as np
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Null

from app.models.domain import (
    ChannelIgnoreReason,
    DataSource,
    DerivedMetric,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
    UnitResolutionState,
    mapping_unit_state_fits,
)

JsonValue: TypeAlias = (
    str | int | float | bool | None | Mapping[str, "JsonValue"] | Sequence["JsonValue"]
)


def json_safe(value: object) -> JsonValue:
    """Convert mappings, tuples and numpy scalars to plain JSON values."""
    if isinstance(value, Mapping):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, np.generic):
        return cast(JsonValue, value.item())
    return cast(JsonValue, value)


def json_object(value: object) -> dict[str, JsonValue]:
    """Convert a mapping to a plain JSON object."""
    return cast(dict[str, JsonValue], json_safe(value))


class MeasurementSnapshot(TypedDict):
    """Serialized curated measurement state for curation before/after payloads."""

    id: str
    quality: str
    value_numeric: float | None
    value_text: str | None
    value_json: JsonValue | None
    measurement_metadata: Mapping[str, JsonValue] | None
    measurement_type_id: str | None
    measurement_type_version: int | None


class MappingSnapshot(TypedDict):
    """Serialized metric mapping state for curation and mapping audit payloads."""

    id: str
    data_source_id: str
    column_name: str
    measurement_type_id: str | None
    measurement_type_code: str | None
    unit_id: str | None
    unit_symbol: str | None
    unit_resolution: str
    unit_symbol_raw: str | None
    resolution_method: str
    confidence: float | None
    candidates: Sequence[JsonValue]
    is_confirmed: bool
    ignore_reason: ChannelIgnoreReason | None


class MeasurementListState(TypedDict):
    """Before/after payload for measurement-only curation actions."""

    measurements: list[MeasurementSnapshot]


class MappingCounts(TypedDict):
    """Counts of rows affected by a metric remap."""

    raw_rows: int
    curated_rows: int


class CurationReplaySnapshot(TypedDict):
    """Action-level replay outcome stored on an ingestion job."""

    replayed_action_ids: list[str]
    orphaned_action_ids: list[str]


class RequestedMapping(TypedDict):
    """User-requested target mapping values for remap_metric."""

    measurement_type_code: str
    measurement_type_id: str
    unit_id: str | None
    unit_symbol: str | None
    clear_unit: bool
    confirm_mapping: bool


class JobSnapshot(TypedDict):
    """Serialized ingestion job state embedded in curation action payloads."""

    id: str
    data_source_id: str
    status: str
    current_step: str | None
    started_at: str | None
    completed_at: str | None
    error_message: str | None
    curation_replay: CurationReplaySnapshot


class ErrorSnapshot(TypedDict):
    """Serialized exception details for failed remap/reversal actions."""

    type: str
    message: str


class WorkerFailureSnapshot(TypedDict):
    """Structured worker failure payload stored on ingestion jobs."""

    code: str
    error_type: str
    message: str
    job_id: str
    data_source_id: str
    attempt: int


class DerivedMetricMaterializationSnapshot(TypedDict):
    """Audit payload for one derived-metric recomputation."""

    run_id: str
    analysis_run_id: str
    derived_metric_ids: list[str]
    method_version: str
    quality_filter: list[str]
    lineage_hash: str
    count: int


class AnalysisVariableState(TypedDict):
    """In-memory grouped measurements for analysis calculations."""

    code: str
    times: list[float]
    values: list[float]
    measurement_ids: list[str]
    display_name: str
    unit: str | None
    units: list[str]
    method: str | None
    basis: str | None
    qualities: list[str]
    measurement_type_id: UUID | None


class AnalysisMethodVersion(StrEnum):
    """Stable method-version identifiers for persisted analysis artifacts."""

    BIOPROCESS_CALCULATOR_V4 = "bioprocess-calculator:v4"


class AnalysisWarningCode(StrEnum):
    """Canonical compatibility warning codes shared by analysis and comparison."""

    UNIT_MISMATCH = "unit_mismatch"
    BASIS_MISMATCH = "basis_mismatch"
    METHOD_MISMATCH = "method_mismatch"
    MISSING_ROLE = "missing_role"
    MISSING_ANCHOR = "missing_anchor"
    MISSING_PHASE = "missing_phase"
    UNSAFE_CONVERSION = "unsafe_conversion"
    SPARSE_DATA = "sparse_data"
    LOW_QUALITY_DATA = "low_quality_data"
    LEGACY_METRIC_IDENTITY = "legacy_metric_identity"
    SERIES_DOWNSAMPLED = "series_downsampled"
    MISSING_ABSOLUTE_TIMESTAMPS = "missing_absolute_timestamps"
    METADATA_INCOMPLETE = "metadata_incomplete"
    MISSING_RELATIVE_TIME = "missing_relative_time"
    NON_NUMERIC_SKIPPED = "non_numeric_skipped"
    NO_CURATED_MEASUREMENTS = "no_curated_measurements"
    RESOLVER_EXCLUSION = "resolver_exclusion"
    INELIGIBLE_OBSERVATIONS = "ineligible_observations"
    MULTIPLE_SERIES = "multiple_series"
    NO_ELIGIBLE_SERIES = "no_eligible_series"
    NO_EXPONENTIAL_WINDOW = "no_exponential_window"


class AnalysisWarning(TypedDict):
    """Canonical structured warning shape for analysis compatibility diagnostics."""

    code: str
    message: str
    detail: Mapping[str, JsonValue]


class AnalysisVariableSnapshot(TypedDict):
    """Serialized selected-variable identity for analysis runs."""

    code: str
    display_name: str
    unit: str | None
    measurement_type_id: str | None


class AnalysisResultSpec(TypedDict, total=False):
    """Typed intermediate payload for one persisted analysis result."""

    result_type: str
    measurement_type_id: UUID | None
    variable_code: str
    variable_display_name: str
    scalar_outputs: JsonValue
    series_outputs: JsonValue
    window_outputs: JsonValue
    warnings: list[AnalysisWarning]


class RemapBeforeState(TypedDict):
    """Before-state payload for remap actions."""

    mapping: MappingSnapshot
    affected_counts: MappingCounts


class RemapAppliedAfterState(TypedDict):
    """After-state payload for successful remap actions."""

    mapping: MappingSnapshot
    requested_mapping: RequestedMapping
    affected_counts: MappingCounts
    reprocess_job: JobSnapshot


class RemapFailedAfterState(TypedDict):
    """After-state payload for failed remap actions."""

    mapping: MappingSnapshot
    requested_mapping: RequestedMapping
    reprocess_job: JobSnapshot
    error: ErrorSnapshot


class ReverseRemapBeforeState(TypedDict):
    """Before-state payload for remap reversal actions."""

    mapping: MappingSnapshot


class ReverseRemapAppliedAfterState(TypedDict):
    """After-state payload for successful remap reversals."""

    mapping: MappingSnapshot
    affected_counts: MappingCounts
    reprocess_job: JobSnapshot


class ReverseRemapFailedAfterState(TypedDict):
    """After-state payload for failed remap reversals."""

    mapping: MappingSnapshot
    target_mapping: MappingSnapshot
    reprocess_job: JobSnapshot
    error: ErrorSnapshot


CurationBeforeState: TypeAlias = MeasurementListState | RemapBeforeState | ReverseRemapBeforeState
CurationAfterState: TypeAlias = (
    MeasurementListState
    | RemapAppliedAfterState
    | RemapFailedAfterState
    | ReverseRemapAppliedAfterState
    | ReverseRemapFailedAfterState
)


def measurement_snapshot(measurement: Measurement) -> MeasurementSnapshot:
    """Build the canonical curated measurement audit snapshot."""
    value_json = measurement.value_json
    return {
        "id": str(measurement.id),
        "quality": measurement.quality,
        "value_numeric": measurement.value_numeric,
        "value_text": measurement.value_text,
        "value_json": None if isinstance(value_json, Null) else cast(JsonValue, value_json),
        "measurement_metadata": cast(
            Mapping[str, JsonValue] | None,
            measurement.measurement_metadata,
        ),
        "measurement_type_id": (
            str(measurement.measurement_type_id)
            if measurement.measurement_type_id is not None
            else None
        ),
        "measurement_type_version": measurement.measurement_type_version,
    }


def mapping_snapshot(
    mapping: MetricMapping,
    *,
    metric: MeasurementType | None = None,
    unit: Unit | None = None,
) -> MappingSnapshot:
    """Build the canonical metric mapping audit snapshot."""
    return {
        "id": str(mapping.id),
        "data_source_id": str(mapping.data_source_id),
        "column_name": mapping.column_name,
        "measurement_type_id": (
            str(mapping.measurement_type_id)
            if mapping.measurement_type_id is not None
            else None
        ),
        "measurement_type_code": metric.code if metric is not None else None,
        "unit_id": str(mapping.unit_id) if mapping.unit_id else None,
        "unit_symbol": unit.symbol if unit is not None else None,
        "unit_resolution": mapping.unit_resolution,
        "unit_symbol_raw": mapping.unit_symbol_raw,
        "resolution_method": mapping.resolution_method,
        "confidence": mapping.confidence,
        "candidates": cast(Sequence[JsonValue], mapping.candidates_json or []),
        "is_confirmed": mapping.is_confirmed,
        "ignore_reason": mapping.ignore_reason,
    }


def mapping_state(db: Session, mapping: MetricMapping) -> MappingSnapshot:
    """Build a mapping snapshot with related metric and unit labels loaded."""
    metric = db.get(MeasurementType, mapping.measurement_type_id)
    unit = db.get(Unit, mapping.unit_id) if mapping.unit_id else None
    return mapping_snapshot(mapping, metric=metric, unit=unit)


def restore_mapping_state(mapping: MetricMapping, snapshot: MappingSnapshot) -> None:
    """Restore mutable mapping fields from a recorded mapping state."""
    measurement_type_id = snapshot["measurement_type_id"]
    mapping.measurement_type_id = (
        coerce_uuid(measurement_type_id)
        if measurement_type_id is not None
        else None
    )
    unit_id = snapshot.get("unit_id")
    mapping.unit_id = coerce_uuid(unit_id) if unit_id else None
    if "unit_resolution" in snapshot:
        mapping.unit_resolution = snapshot["unit_resolution"]
    elif not mapping_unit_state_fits(mapping.unit_resolution, mapping.unit_id):
        mapping.unit_resolution = (
            UnitResolutionState.RESOLVED.value
            if mapping.unit_id is not None
            else UnitResolutionState.ABSENT.value
        )
    if "unit_symbol_raw" in snapshot:
        mapping.unit_symbol_raw = snapshot["unit_symbol_raw"]
    mapping.resolution_method = snapshot["resolution_method"]
    mapping.confidence = snapshot["confidence"]
    mapping.candidates_json = snapshot.get("candidates") or []
    mapping.is_confirmed = snapshot["is_confirmed"]
    mapping.ignore_reason = snapshot.get("ignore_reason")


def mapping_counts(db: Session, mapping: MetricMapping) -> MappingCounts:
    """Count raw and curated rows affected by a metric mapping."""
    raw_count = (
        db.query(MeasurementRaw)
        .filter(
            MeasurementRaw.data_source_id == mapping.data_source_id,
            MeasurementRaw.column_name == mapping.column_name,
        )
        .count()
    )
    curated_count = (
        db.query(Measurement)
        .join(
            MeasurementNormalized,
            Measurement.normalized_measurement_id == MeasurementNormalized.id,
        )
        .filter(MeasurementNormalized.metric_mapping_id == mapping.id)
        .count()
    )
    return {
        "raw_rows": raw_count,
        "curated_rows": curated_count,
    }


def job_snapshot(job: IngestionJob) -> JobSnapshot:
    """Build the canonical ingestion job state embedded in curation payloads."""
    started_at = getattr(job, "started_at", None)
    completed_at = getattr(job, "completed_at", None)
    details = getattr(job, "step_details", None) or {}
    raw_replay = details.get("curation_replay")
    replay = raw_replay if isinstance(raw_replay, Mapping) else {}
    return {
        "id": str(job.id),
        "data_source_id": str(job.data_source_id),
        "status": job.status,
        "current_step": getattr(job, "current_step", None),
        "started_at": started_at.isoformat() if started_at else None,
        "completed_at": completed_at.isoformat() if completed_at else None,
        "error_message": getattr(job, "error_message", None),
        "curation_replay": {
            "replayed_action_ids": [
                str(value) for value in replay.get("replayed_action_ids", [])
            ],
            "orphaned_action_ids": [
                str(value) for value in replay.get("orphaned_action_ids", [])
            ],
        },
    }


def derived_metric_materialization_snapshot(
    metrics: Sequence[DerivedMetric],
    *,
    run_id: UUID,
    analysis_run_id: UUID,
    method_version: str,
    quality_filter: Sequence[str],
    lineage_hash: str,
) -> DerivedMetricMaterializationSnapshot:
    """Build the canonical derived-metric materialization audit payload."""
    return {
        "run_id": str(run_id),
        "analysis_run_id": str(analysis_run_id),
        "derived_metric_ids": [str(metric.id) for metric in metrics],
        "method_version": method_version,
        "quality_filter": list(quality_filter),
        "lineage_hash": lineage_hash,
        "count": len(metrics),
    }


def remap_audit_metadata(
    db: Session,
    mapping: MetricMapping,
    *,
    job_id: str | None,
    job_status: str,
    affected_counts: MappingCounts,
) -> Mapping[str, JsonValue]:
    """Build audit target metadata for a remap action."""
    data_source = db.get(DataSource, mapping.data_source_id)
    return {
        "mapping_id": str(mapping.id),
        "data_source_id": str(mapping.data_source_id),
        "column_name": mapping.column_name,
        "run_ids": [str(data_source.run_id)] if data_source else [],
        "reprocess_job_id": job_id,
        "reprocess_job_status": job_status,
        "affected_counts": {
            "raw_rows": affected_counts["raw_rows"],
            "curated_rows": affected_counts["curated_rows"],
        },
    }


def coerce_uuid(value: str | UUID) -> UUID:
    """Return ``value`` as a UUID."""
    return value if isinstance(value, UUID) else UUID(str(value))


def analysis_variable_snapshot(
    variable: AnalysisVariableState,
) -> AnalysisVariableSnapshot:
    """Build the persisted selected-variable analysis snapshot."""
    measurement_type_id = variable.get("measurement_type_id")
    return {
        "code": variable["code"],
        "display_name": variable["display_name"],
        "unit": variable.get("unit"),
        "measurement_type_id": (
            str(measurement_type_id) if measurement_type_id is not None else None
        ),
    }


def analysis_warning_snapshot(
    *,
    code: AnalysisWarningCode,
    message: str,
    detail: Mapping[str, JsonValue] | None = None,
) -> AnalysisWarning:
    """Build the canonical structured analysis warning snapshot."""
    return {
        "code": code.value,
        "message": message,
        "detail": detail or {},
    }
