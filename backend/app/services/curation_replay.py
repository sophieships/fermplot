"""Replay stable curated corrections onto a replacement ingestion generation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TypedDict, cast

from sqlalchemy import String, and_, cast as sql_cast, null, or_
from sqlalchemy.orm import Session

from app.models.domain import (
    AuditAction,
    AuditLog,
    CurationAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    TargetType,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import JsonValue, MeasurementSnapshot
from app.services.curation_target_identity import TargetIdentity

REPLAYABLE_ACTIONS = frozenset(
    {"mark_invalid", "mark_suspect", "restore_quality", "edit_value", "remap_metric"}
)
QUALITY_ACTIONS = frozenset({"mark_invalid", "mark_suspect", "restore_quality"})


class CurationReplaySummary(TypedDict):
    """Action identifiers replayed or orphaned during one replacement attempt."""

    replayed_action_ids: list[str]
    orphaned_action_ids: list[str]


def load_replay_actions(
    db: Session,
    *,
    data_source: DataSource,
) -> list[CurationAction]:
    """Return ordered applied corrections associated with one data source."""
    source_measurement_ids = {
        str(row[0])
        for row in (
            db.query(Measurement.id)
            .join(
                MeasurementNormalized,
                Measurement.normalized_measurement_id == MeasurementNormalized.id,
            )
            .filter(MeasurementNormalized.data_source_id == data_source.id)
            .all()
        )
    }
    actions = (
        db.query(CurationAction)
        .join(
            AuditLog,
            and_(
                AuditLog.action == AuditAction.CREATE,
                AuditLog.target_type == TargetType.CURATION_ACTION,
                AuditLog.target_id == sql_cast(CurationAction.id, String),
            ),
        )
        .filter(
            CurationAction.workspace_id == data_source.workspace_id,
            CurationAction.status == "applied",
            CurationAction.action_type.in_(REPLAYABLE_ACTIONS),
        )
        .order_by(AuditLog.id)
        .all()
    )
    return [
        action
        for action in actions
        if _action_targets_source(action, data_source, source_measurement_ids)
    ]


def replay_curation_actions(
    db: Session,
    *,
    job: IngestionJob,
    data_source: DataSource,
    actions: Sequence[CurationAction],
    ctx: AuditContext,
) -> CurationReplaySummary:
    """Apply correction after-states to the replacement generation and audit each outcome."""
    if not actions:
        return {"replayed_action_ids": [], "orphaned_action_ids": []}
    _, primary_index, secondary_index = _generation_measurement_indexes(
        db,
        job.id,
    )
    generation_columns = {
        (str(row.data_source_id), row.column_name)
        for row in (
            db.query(MeasurementRaw.data_source_id, MeasurementRaw.column_name)
            .filter(MeasurementRaw.job_id == job.id)
            .distinct()
            .all()
        )
    }
    replayed_action_ids = []
    orphaned_action_ids = []

    for action in actions:
        identities = cast(list[TargetIdentity], action.target_identity or [])
        replayed_measurements: list[Measurement] = []
        if action.action_type == "remap_metric":
            replayed = _column_target_exists(identities, generation_columns)
        else:
            replayed_measurements = _resolve_measurement_targets(
                identities,
                primary_index,
                secondary_index,
            )
            replayed = bool(replayed_measurements) and _apply_action_after_state(
                action,
                replayed_measurements,
            )

        event = "curation_replayed" if replayed else "curation_orphaned"
        destination = replayed_action_ids if replayed else orphaned_action_ids
        destination.append(str(action.id))
        audit_written = log_event(
            db,
            ctx=ctx,
            action=AuditAction.UPDATE,
            target_type=TargetType.CURATION_ACTION,
            target_id=str(action.id),
            before={"status": action.status},
            after={
                "event": event,
                "curation_action_id": str(action.id),
                "ingestion_job_id": str(job.id),
                "measurement_ids": [str(measurement.id) for measurement in replayed_measurements],
            },
            workspace_id=data_source.workspace_id,
            idempotency_key=_replay_event_key(job, event, action),
        )
        if not audit_written:
            raise RuntimeError(f"{event} audit log write failed for {action.id}")

    db.flush()
    return {
        "replayed_action_ids": replayed_action_ids,
        "orphaned_action_ids": orphaned_action_ids,
    }


def resolve_current_measurement_targets(
    db: Session,
    *,
    identities: Sequence[TargetIdentity],
    workspace_id,
) -> list[Measurement]:
    """Resolve stable identities against current canonical or manual measurements."""
    rows = (
        db.query(Measurement, MeasurementRaw)
        .outerjoin(
            MeasurementNormalized,
            Measurement.normalized_measurement_id == MeasurementNormalized.id,
        )
        .outerjoin(
            MeasurementRaw,
            MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
        )
        .outerjoin(
            IngestionJob,
            Measurement.ingestion_job_id == IngestionJob.id,
        )
        .filter(
            Measurement.workspace_id == workspace_id,
            or_(
                Measurement.ingestion_job_id.is_(None),
                IngestionJob.status == "completed",
            ),
        )
        .all()
    )
    _, primary_index, secondary_index = _measurement_indexes(rows)
    return _resolve_measurement_targets(
        identities,
        primary_index,
        secondary_index,
    )


def _action_targets_source(
    action: CurationAction,
    data_source: DataSource,
    source_measurement_ids: set[str],
) -> bool:
    source_id = str(data_source.id)
    for identity in action.target_identity or []:
        if not isinstance(identity, Mapping):
            continue
        if identity.get("kind") == "column" and identity.get("data_source_id") == source_id:
            return True
        primary = identity.get("primary")
        if isinstance(primary, Mapping) and primary.get("data_source_id") == source_id:
            return True

    affected_ids = {str(measurement_id) for measurement_id in action.affected_measurement_ids or []}
    if affected_ids & source_measurement_ids:
        return True
    metadata = action.audit_target_metadata or {}
    file_ids = {str(file_id) for file_id in metadata.get("file_ids", [])}
    return (
        data_source.uploaded_file_id is not None and str(data_source.uploaded_file_id) in file_ids
    )


def _generation_measurement_indexes(
    db: Session,
    job_id,
) -> tuple[
    list[Measurement],
    dict[tuple[str, int, str], Measurement],
    dict[tuple[str, str, object], list[Measurement]],
]:
    rows = (
        db.query(Measurement, MeasurementRaw)
        .join(
            MeasurementNormalized,
            Measurement.normalized_measurement_id == MeasurementNormalized.id,
        )
        .join(
            MeasurementRaw,
            MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
        )
        .filter(Measurement.ingestion_job_id == job_id)
        .all()
    )
    return _measurement_indexes(rows)


def _measurement_indexes(
    rows: Sequence[tuple[Measurement, MeasurementRaw | None]],
) -> tuple[
    list[Measurement],
    dict[tuple[str, int, str], Measurement],
    dict[tuple[str, str, object], list[Measurement]],
]:
    measurements = []
    primary_index = {}
    secondary_index: dict[tuple[str, str, object], list[Measurement]] = {}
    for measurement, raw in rows:
        measurements.append(measurement)
        if raw is not None:
            primary_index[(str(raw.data_source_id), raw.row_index, raw.column_name)] = measurement
        key = _measurement_secondary_key(measurement)
        secondary_index.setdefault(key, []).append(measurement)
    return measurements, primary_index, secondary_index


def _measurement_secondary_key(measurement: Measurement) -> tuple[str, str, object]:
    if measurement.ts_utc is not None:
        return (
            str(measurement.measurement_type_id),
            "ts_utc",
            measurement.ts_utc,
        )
    return (
        str(measurement.measurement_type_id),
        "time_hours",
        measurement.time_hours,
    )


def _identity_secondary_key(
    identity: TargetIdentity,
) -> tuple[str, str, object] | None:
    secondary = identity.get("secondary")
    if not isinstance(secondary, Mapping):
        return None
    measurement_type_id = secondary.get("measurement_type_id")
    if not isinstance(measurement_type_id, str):
        return None
    ts_utc = secondary.get("ts_utc")
    if isinstance(ts_utc, str):
        try:
            return measurement_type_id, "ts_utc", datetime.fromisoformat(ts_utc)
        except ValueError:
            return None
    time_hours = secondary.get("time_hours")
    if isinstance(time_hours, int | float) and not isinstance(time_hours, bool):
        return measurement_type_id, "time_hours", float(time_hours)
    return None


def _resolve_measurement_targets(
    identities: Sequence[TargetIdentity],
    primary_index: Mapping[tuple[str, int, str], Measurement],
    secondary_index: Mapping[tuple[str, str, object], list[Measurement]],
) -> list[Measurement]:
    resolved = []
    for identity in identities:
        if identity.get("kind") != "measurement":
            return []
        measurement = None
        primary = identity.get("primary")
        if isinstance(primary, Mapping):
            data_source_id = primary.get("data_source_id")
            row_index = primary.get("row_index")
            column_name = primary.get("column_name")
            if (
                isinstance(data_source_id, str)
                and isinstance(row_index, int)
                and not isinstance(row_index, bool)
                and isinstance(column_name, str)
            ):
                measurement = primary_index.get((data_source_id, row_index, column_name))
        if measurement is None:
            secondary_key = _identity_secondary_key(identity)
            secondary_matches = secondary_index.get(secondary_key, [])
            if len(secondary_matches) == 1:
                measurement = secondary_matches[0]
        if measurement is None or measurement in resolved:
            return []
        resolved.append(measurement)
    return resolved


def _apply_action_after_state(
    action: CurationAction,
    measurements: Sequence[Measurement],
) -> bool:
    snapshots = (action.after_state or {}).get("measurements")
    affected_ids = action.affected_measurement_ids or []
    if not isinstance(snapshots, list) or len(affected_ids) != len(measurements):
        return False
    snapshots_by_id = {
        snapshot.get("id"): snapshot
        for snapshot in snapshots
        if isinstance(snapshot, Mapping) and isinstance(snapshot.get("id"), str)
    }
    ordered_snapshots = [snapshots_by_id.get(str(target_id)) for target_id in affected_ids]
    if len(ordered_snapshots) != len(measurements) or any(
        snapshot is None for snapshot in ordered_snapshots
    ):
        return False

    for measurement, raw_snapshot in zip(
        measurements,
        ordered_snapshots,
        strict=True,
    ):
        snapshot = cast(MeasurementSnapshot, raw_snapshot)
        if action.action_type in QUALITY_ACTIONS:
            quality = snapshot.get("quality")
            if not isinstance(quality, str):
                return False
            measurement.quality = quality
        elif action.action_type == "edit_value":
            measurement.value_numeric = snapshot.get("value_numeric")
            measurement.value_text = snapshot.get("value_text")
            value_json = cast(JsonValue | None, snapshot.get("value_json"))
            measurement.value_json = value_json if value_json is not None else null()
        else:
            return False
    return True


def _column_target_exists(
    identities: Sequence[TargetIdentity],
    generation_columns: set[tuple[str, str]],
) -> bool:
    if len(identities) != 1:
        return False
    identity = identities[0]
    data_source_id = identity.get("data_source_id")
    column_name = identity.get("column_name")
    return (
        identity.get("kind") == "column"
        and isinstance(data_source_id, str)
        and isinstance(column_name, str)
        and (data_source_id, column_name) in generation_columns
    )


def _replay_event_key(
    job: IngestionJob,
    event: str,
    action: CurationAction,
) -> str:
    return f"{job.id}:{job.job_attempt or 0}:{event}:{action.id}"
