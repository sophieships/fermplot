"""Typed JSON snapshots used by curation and audit records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from typing import NotRequired, TypeAlias, TypedDict, cast
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.domain import (
    AuditAction,
    AuditLog,
    ChannelIgnoreReason,
    CurationAction,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    TargetType,
    Unit,
    UnitResolutionState,
    mapping_unit_state_fits,
)
from app.services.column_resolution import PROFILE_METHOD
from app.services.unit_resolution import load_unit_resolver

JsonValue: TypeAlias = (
    str | int | float | bool | None | Mapping[str, "JsonValue"] | Sequence["JsonValue"]
)


class MeasurementSnapshot(TypedDict):
    """State of one point, keyed by its source cell, in curation before/after payloads."""

    data_source_id: str
    column_name: str
    row_index: int
    quality: str
    value_numeric: float | None
    measurement_type_id: str
    measurement_type_version: int | None
    # Absent from an action recorded before snapshots held the unit.
    unit: NotRequired[str | None]


class MappingSnapshot(TypedDict):
    """Serialized metric mapping state for curation and mapping audit payloads."""

    id: str
    data_source_id: str
    column_name: str
    measurement_type_id: str | None
    measurement_type_code: str | None
    unit_id: str | None
    unit_symbol: str | None
    unit_origin: NotRequired[str | None]
    unit_resolution: str
    unit_symbol_raw: str | None
    resolution_method: str
    confidence: float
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


class AnalysisWarningCode(StrEnum):
    """Canonical compatibility warning codes shared by analysis and comparison."""

    UNIT_MISMATCH = "unit_mismatch"
    BASIS_MISMATCH = "basis_mismatch"
    METHOD_MISMATCH = "method_mismatch"
    MISSING_ANCHOR = "missing_anchor"
    MISSING_PHASE = "missing_phase"
    UNSAFE_CONVERSION = "unsafe_conversion"
    LEGACY_METRIC_IDENTITY = "legacy_metric_identity"
    SERIES_DOWNSAMPLED = "series_downsampled"
    MISSING_ABSOLUTE_TIMESTAMPS = "missing_absolute_timestamps"
    METADATA_INCOMPLETE = "metadata_incomplete"
    MISSING_RELATIVE_TIME = "missing_relative_time"
    NON_NUMERIC_SKIPPED = "non_numeric_skipped"
    NO_CURATED_MEASUREMENTS = "no_curated_measurements"
    RESOLVER_EXCLUSION = "resolver_exclusion"


class AnalysisWarning(TypedDict):
    """Canonical structured warning shape for analysis compatibility diagnostics."""

    code: str
    message: str
    detail: Mapping[str, JsonValue]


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
            str(mapping.measurement_type_id) if mapping.measurement_type_id is not None else None
        ),
        "measurement_type_code": metric.code if metric is not None else None,
        "unit_id": str(mapping.unit_id) if mapping.unit_id else None,
        "unit_symbol": unit.symbol if unit is not None else None,
        "unit_origin": mapping.unit_origin,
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


def _legacy_header_unit(
    db: Session, mapping: MetricMapping, recorded_before: datetime | None
) -> bool:
    with db.no_autoflush:
        stated = load_unit_resolver(db).resolve_stated(mapping.unit_symbol_raw).unit
        if stated is not None and stated.id == mapping.unit_id:
            return True
        if recorded_before is None:
            return False
        # Older evidence could infer "mapping" when a header alias stopped resolving.
        evidence = {
            "schema_version": 1,
            "mapping_id": str(mapping.id),
            "mapping_resolution_method": mapping.resolution_method,
            "unit_origin": "header",
        }
        recorded = (
            select(MeasurementChannel.id)
            .join(IngestionJob, IngestionJob.id == MeasurementChannel.ingestion_job_id)
            .where(
                MeasurementChannel.data_source_id == mapping.data_source_id,
                MeasurementChannel.column_name == mapping.column_name,
                MeasurementChannel.measurement_type_id == mapping.measurement_type_id,
                MeasurementChannel.source_unit_id == mapping.unit_id,
                MeasurementChannel.unit_resolution == "resolved",
                MeasurementChannel.unit_evidence.contains(evidence),
                IngestionJob.completed_at < recorded_before,
            )
            .exists()
        )
        return bool(db.scalar(select(recorded)))


def _legacy_operator_unit(db: Session, mapping: MetricMapping, remap: CurationAction) -> bool:
    mapping_id = str(mapping.id)
    unit_id = str(mapping.unit_id)
    with db.no_autoflush:
        remap_audit_id = db.scalar(
            select(func.min(AuditLog.id)).where(
                AuditLog.workspace_id == remap.workspace_id,
                AuditLog.target_type == TargetType.CURATION_ACTION,
                AuditLog.target_id == str(remap.id),
                AuditLog.action == AuditAction.CREATE,
            )
        )
        events = select(AuditLog).where(
            AuditLog.workspace_id == remap.workspace_id,
            or_(
                (AuditLog.target_type == TargetType.METRIC_MAPPING)
                & (AuditLog.target_id == mapping_id)
                & (AuditLog.action == AuditAction.UPDATE),
                (AuditLog.target_type == TargetType.CURATION_ACTION)
                & (AuditLog.action == AuditAction.CREATE)
                & AuditLog.after_json.contains(
                    {"mapping": {"id": mapping_id}, "curation_action": {"status": "applied"}}
                ),
            ),
        )
        # Audit timestamps can precede a lock wait. The remap's audit ID bounds the writes.
        if remap_audit_id is None:
            events = events.where(AuditLog.event_time < remap.created_at)
        else:
            events = events.where(AuditLog.id < remap_audit_id)
        reversed_remap_id = None
        for event in db.scalars(events.order_by(AuditLog.id.desc())):
            is_patch = event.target_type == TargetType.METRIC_MAPPING
            if reversed_remap_id is not None:
                if not is_patch and event.target_id == reversed_remap_id:
                    reversed_remap_id = None
                continue
            before, after = event.before_json or {}, event.after_json or {}
            curation_action = after.get("curation_action", {})
            requested = None
            if not is_patch:
                requested = (after.get("requested_mapping") or {}).get("unit_id")
                before, after = before.get("mapping", {}), after["mapping"]
            if "unit_id" not in before or "unit_id" not in after:
                return False
            before_resolution = before.get("unit_resolution")
            after_resolution = after.get("unit_resolution")
            matches_unit = after["unit_id"] == unit_id and after_resolution in (
                None,
                UnitResolutionState.RESOLVED,
            )
            if (
                curation_action.get("action_type") == "reverse_action"
                and "unit_origin" not in after
            ):
                reversed_remap_id = curation_action.get("reversed_action_id")
                if not matches_unit or reversed_remap_id is None:
                    return False
                continue
            changed = before["unit_id"] != after["unit_id"] or (
                before_resolution is not None
                and after_resolution is not None
                and before_resolution != after_resolution
            )
            origin_changed = before.get("unit_origin") != after.get("unit_origin")
            if requested is None and not changed and not origin_changed:
                continue
            return matches_unit and (
                requested == unit_id
                or after.get("unit_origin") == "mapping"
                or (is_patch and changed and "unit_origin" not in after)
            )
    return False


def restore_mapping_state(
    db: Session,
    mapping: MetricMapping,
    snapshot: MappingSnapshot,
    *,
    remap: CurationAction | None = None,
) -> None:
    """Restore mutable mapping fields from a recorded mapping state."""
    measurement_type_id = snapshot["measurement_type_id"]
    mapping.measurement_type_id = (
        coerce_uuid(measurement_type_id) if measurement_type_id is not None else None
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
    if "unit_origin" in snapshot:
        mapping.unit_origin = snapshot["unit_origin"]
    elif mapping.unit_id is None:
        mapping.unit_origin = None
    elif mapping.unit_resolution == UnitResolutionState.ABSENT_DEFAULT:
        mapping.unit_origin = "metric_default"
    elif mapping.resolution_method == PROFILE_METHOD:
        mapping.unit_origin = "profile"
    elif remap is not None and _legacy_operator_unit(db, mapping, remap):
        mapping.unit_origin = "mapping"
    elif _legacy_header_unit(db, mapping, remap.created_at if remap is not None else None):
        mapping.unit_origin = "header"
    else:
        mapping.unit_id = None
        mapping.unit_resolution = UnitResolutionState.EXPLICIT_UNRESOLVED.value
        mapping.unit_origin = None
    mapping.confidence = snapshot["confidence"]
    mapping.candidates_json = snapshot.get("candidates") or []
    mapping.is_confirmed = snapshot["is_confirmed"]
    mapping.ignore_reason = snapshot.get("ignore_reason")


def mapping_counts(db: Session, mapping: MetricMapping) -> MappingCounts:
    """Count the stored points of a mapping's column, and those its mapping normalized."""
    points = func.sum(MeasurementChannel.point_count)
    raw_count, curated_count = (
        db.query(
            func.coalesce(points, 0),
            func.coalesce(points.filter(MeasurementChannel.metric_mapping_id == mapping.id), 0),
        )
        .filter(
            MeasurementChannel.data_source_id == mapping.data_source_id,
            MeasurementChannel.column_name == mapping.column_name,
        )
        .one()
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
            "replayed_action_ids": [str(value) for value in replay.get("replayed_action_ids", [])],
            "orphaned_action_ids": [str(value) for value in replay.get("orphaned_action_ids", [])],
        },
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
