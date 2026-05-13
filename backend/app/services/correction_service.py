"""Curated measurement correction service."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import cast
from uuid import UUID

from sqlalchemy import null
from sqlalchemy.orm import Session

from app.core.quality import validate_quality_value
from app.models.domain import (
    AuditAction,
    CurationAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    CurationAfterState,
    CurationBeforeState,
    ErrorSnapshot,
    JobSnapshot,
    JsonValue,
    MappingCounts,
    MappingSnapshot,
    MeasurementListState,
    MeasurementSnapshot,
    RemapAppliedAfterState,
    RemapBeforeState,
    RemapFailedAfterState,
    RequestedMapping,
    ReverseRemapAppliedAfterState,
    ReverseRemapBeforeState,
    ReverseRemapFailedAfterState,
    mapping_snapshot,
    measurement_snapshot,
)
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.services.ingestion_pipeline import IngestionPipeline

_UNSET = object()
_MUTATING_ACTIONS = frozenset(
    {"mark_invalid", "mark_suspect", "restore_quality", "edit_value"}
)


class CorrectionService:
    """Apply and journal user-facing corrections to curated measurements."""

    def __init__(self, db: Session):
        self._db = db

    def mark_invalid(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        ctx: AuditContext,
        reason: str,
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Mark curated measurements as bad."""
        return self._apply_quality_action(
            "mark_invalid",
            measurement_ids,
            quality="bad",
            ctx=ctx,
            reason=reason,
            selection_query=selection_query,
        )

    def mark_suspect(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        ctx: AuditContext,
        reason: str,
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Mark curated measurements as suspect."""
        return self._apply_quality_action(
            "mark_suspect",
            measurement_ids,
            quality="suspect",
            ctx=ctx,
            reason=reason,
            selection_query=selection_query,
        )

    def restore_quality(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        ctx: AuditContext,
        reason: str,
        quality: str = "good",
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Restore curated measurements to a valid quality value."""
        return self._apply_quality_action(
            "restore_quality",
            measurement_ids,
            quality=quality,
            ctx=ctx,
            reason=reason,
            selection_query=selection_query,
        )

    def add_deviation_note(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        ctx: AuditContext,
        note: str,
        reason: str | None = None,
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Record a note without mutating curated measurement values."""
        measurements = self._load_measurements(measurement_ids)
        with self._transaction():
            snapshots = [measurement_snapshot(measurement) for measurement in measurements]
            state: MeasurementListState = {"measurements": snapshots}
            return self._record_action(
                action_type="add_deviation_note",
                ctx=ctx,
                reason=reason,
                note=note,
                measurements=measurements,
                before_state=state,
                after_state=state,
                selection_query=selection_query,
            )

    def edit_value(
        self,
        measurement_id: str | UUID,
        *,
        ctx: AuditContext,
        reason: str,
        value_numeric: float | None | object = _UNSET,
        value_text: str | None | object = _UNSET,
        value_json: JsonValue | object = _UNSET,
    ) -> CurationAction:
        """Edit curated value fields while preserving before-state for reversal."""
        updates = {
            field: value
            for field, value in {
                "value_numeric": value_numeric,
                "value_text": value_text,
                "value_json": value_json,
            }.items()
            if value is not _UNSET
        }
        if not updates:
            raise CurationValidationError(
                "edit_value requires at least one value field"
            )
        non_null_updates = [
            field for field, value in updates.items() if value is not None
        ]
        if len(non_null_updates) != 1:
            raise CurationValidationError(
                "edit_value requires exactly one non-null value field"
            )

        measurement = self._load_measurements([measurement_id])[0]
        with self._transaction():
            before = [measurement_snapshot(measurement)]
            target_field = non_null_updates[0]
            for field in ("value_numeric", "value_text", "value_json"):
                if field == target_field:
                    setattr(measurement, field, updates[field])
                else:
                    self._clear_value_field(measurement, field)
            after = [measurement_snapshot(measurement)]
            before_state: MeasurementListState = {"measurements": before}
            after_state: MeasurementListState = {"measurements": after}
            return self._record_action(
                action_type="edit_value",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=[measurement],
                before_state=before_state,
                after_state=after_state,
            )

    def remap_metric(
        self,
        mapping_id: str | UUID,
        *,
        ctx: AuditContext,
        reason: str,
        measurement_type_code: str,
        unit_id: str | UUID | None = None,
        unit_symbol: str | None = None,
        clear_unit: bool = False,
        confirm_mapping: bool = True,
    ) -> CurationAction:
        """Remap one persisted MetricMapping and reprocess its data source."""
        mapping = self._load_mapping(mapping_id)
        return self._remap_loaded_mapping(
            mapping,
            ctx=ctx,
            reason=reason,
            measurement_type_code=measurement_type_code,
            unit_id=unit_id,
            unit_symbol=unit_symbol,
            clear_unit=clear_unit,
            confirm_mapping=confirm_mapping,
            selection_query={"metric_mapping_id": str(mapping.id)},
        )

    def remap_data_source_column(
        self,
        data_source_id: str | UUID,
        column_name: str,
        *,
        ctx: AuditContext,
        reason: str,
        measurement_type_code: str,
        unit_id: str | UUID | None = None,
        unit_symbol: str | None = None,
        clear_unit: bool = False,
        confirm_mapping: bool = True,
    ) -> CurationAction:
        """Remap the persisted MetricMapping for a data-source column."""
        mapping = self._load_mapping_for_column(data_source_id, column_name)
        return self._remap_loaded_mapping(
            mapping,
            ctx=ctx,
            reason=reason,
            measurement_type_code=measurement_type_code,
            unit_id=unit_id,
            unit_symbol=unit_symbol,
            clear_unit=clear_unit,
            confirm_mapping=confirm_mapping,
            selection_query={
                "data_source_id": str(mapping.data_source_id),
                "column_name": mapping.column_name,
            },
        )

    def reverse_action(
        self,
        action_id: str | UUID,
        *,
        ctx: AuditContext,
        reason: str,
    ) -> CurationAction:
        """Reverse a prior correction by restoring its recorded before-state."""
        action = self._db.get(CurationAction, self._coerce_uuid(action_id))
        if action is None:
            raise CurationNotFoundError("CurationAction", str(action_id))
        if action.action_type == "reverse_action":
            raise CurationConflictError("reverse_action records cannot be reversed")
        if action.status != "applied":
            raise CurationConflictError(f"CurationAction {action_id} is not applied")
        if action.action_type == "remap_metric":
            return self._reverse_remap_metric(
                action,
                ctx=ctx,
                reason=reason,
            )

        snapshots = cast(
            list[MeasurementSnapshot],
            (action.before_state or {}).get("measurements", []),
        )
        if action.action_type in _MUTATING_ACTIONS and not snapshots:
            raise CurationValidationError(
                f"CurationAction {action_id} has no reversible measurement state"
            )
        measurement_ids = [snapshot["id"] for snapshot in snapshots]
        measurements = self._load_measurements(measurement_ids) if measurement_ids else []
        with self._transaction():
            before = [measurement_snapshot(measurement) for measurement in measurements]

            measurement_map = {str(measurement.id): measurement for measurement in measurements}
            for snapshot in snapshots:
                measurement = measurement_map.get(snapshot["id"])
                if measurement is not None:
                    self._restore_measurement_snapshot(measurement, snapshot)

            after = [measurement_snapshot(measurement) for measurement in measurements]
            before_state: MeasurementListState = {"measurements": before}
            after_state: MeasurementListState = {"measurements": after}
            reversal = self._record_action(
                action_type="reverse_action",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=measurements,
                before_state=before_state,
                after_state=after_state,
                reversed_action_id=action.id,
            )
            action.status = "reversed"
            action.reversed_by_action_id = reversal.id
            self._db.flush()
            return reversal

    def _apply_quality_action(
        self,
        action_type: str,
        measurement_ids: Iterable[str | UUID],
        *,
        quality: str,
        ctx: AuditContext,
        reason: str,
        selection_query: Mapping[str, JsonValue] | None,
    ) -> CurationAction:
        validate_quality_value(quality)
        measurements = self._load_measurements(measurement_ids)
        with self._transaction():
            before = [measurement_snapshot(measurement) for measurement in measurements]
            for measurement in measurements:
                measurement.quality = quality
            after = [measurement_snapshot(measurement) for measurement in measurements]
            before_state: MeasurementListState = {"measurements": before}
            after_state: MeasurementListState = {"measurements": after}
            return self._record_action(
                action_type=action_type,
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=measurements,
                before_state=before_state,
                after_state=after_state,
                selection_query=selection_query,
            )

    def _load_mapping(self, mapping_id: str | UUID) -> MetricMapping:
        mapping = self._db.get(MetricMapping, self._coerce_uuid(mapping_id))
        if mapping is None:
            raise CurationNotFoundError("MetricMapping", str(mapping_id))
        return mapping

    def _load_mapping_for_column(
        self,
        data_source_id: str | UUID,
        column_name: str,
    ) -> MetricMapping:
        mapping = (
            self._db.query(MetricMapping)
            .filter(
                MetricMapping.data_source_id == self._coerce_uuid(data_source_id),
                MetricMapping.column_name == column_name,
            )
            .first()
        )
        if mapping is None:
            raise CurationNotFoundError(
                "MetricMapping for data source",
                f"{data_source_id} column {column_name!r}",
            )
        return mapping

    def _load_metric_by_code(self, code: str) -> MeasurementType:
        metric = (
            self._db.query(MeasurementType)
            .filter(
                MeasurementType.code == code,
                MeasurementType.is_active.is_(True),
            )
            .first()
        )
        if metric is None:
            raise CurationNotFoundError("Active metric", repr(code))
        return metric

    def _resolve_unit(
        self,
        unit_id: str | UUID | None,
        unit_symbol: str | None,
    ) -> Unit | None:
        if unit_id is not None:
            unit = self._db.get(Unit, self._coerce_uuid(unit_id))
            if unit is None:
                raise CurationNotFoundError("Unit", str(unit_id))
            return unit
        if unit_symbol is not None:
            unit = self._db.query(Unit).filter(Unit.symbol == unit_symbol).first()
            if unit is None:
                raise CurationNotFoundError("Unit", repr(unit_symbol))
            return unit
        return None

    def _validate_unit_selector(
        self,
        unit_id: str | UUID | None,
        unit_symbol: str | None,
        clear_unit: bool,
    ) -> None:
        unit_selectors = [
            unit_id is not None,
            unit_symbol is not None,
            clear_unit,
        ]
        if sum(unit_selectors) > 1:
            raise CurationValidationError(
                "Use only one of unit_id, unit_symbol, or clear_unit"
            )

    def _apply_remap(
        self,
        mapping: MetricMapping,
        *,
        target_metric: MeasurementType,
        target_unit: Unit | None,
        clear_unit: bool,
        confirm_mapping: bool,
    ) -> None:
        mapping.measurement_type_id = target_metric.id
        if clear_unit:
            mapping.unit_id = None
        elif target_unit is not None:
            mapping.unit_id = target_unit.id
        mapping.resolution_method = "manual"
        mapping.confidence = 100.0
        mapping.candidates_json = []
        if confirm_mapping:
            mapping.is_confirmed = True
        if not mapping.is_confirmed:
            raise CurationValidationError(
                "remap_metric requires a confirmed mapping for reprocess"
            )

    def _mapping_state(self, mapping: MetricMapping) -> MappingSnapshot:
        metric = self._db.get(MeasurementType, mapping.measurement_type_id)
        unit = self._db.get(Unit, mapping.unit_id) if mapping.unit_id else None
        return mapping_snapshot(mapping, metric=metric, unit=unit)

    def _restore_mapping_state(
        self,
        mapping: MetricMapping,
        snapshot: MappingSnapshot,
    ) -> None:
        mapping.measurement_type_id = self._coerce_uuid(snapshot["measurement_type_id"])
        unit_id = snapshot.get("unit_id")
        mapping.unit_id = self._coerce_uuid(unit_id) if unit_id else None
        mapping.resolution_method = snapshot["resolution_method"]
        mapping.confidence = snapshot["confidence"]
        mapping.candidates_json = snapshot.get("candidates") or []
        mapping.is_confirmed = snapshot["is_confirmed"]

    def _mapping_counts(self, mapping: MetricMapping) -> MappingCounts:
        raw_count = (
            self._db.query(MeasurementRaw)
            .filter(
                MeasurementRaw.data_source_id == mapping.data_source_id,
                MeasurementRaw.column_name == mapping.column_name,
            )
            .count()
        )
        curated_count = (
            self._db.query(Measurement)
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

    def _job_snapshot(self, job: IngestionJob) -> JobSnapshot:
        return {
            "id": str(job.id),
            "data_source_id": str(job.data_source_id),
            "status": job.status,
            "current_step": getattr(job, "current_step", None),
            "error_message": getattr(job, "error_message", None),
        }

    def _remap_audit_metadata(
        self,
        mapping: MetricMapping,
        *,
        job_id: str | None,
        job_status: str,
        affected_counts: MappingCounts,
    ) -> Mapping[str, JsonValue]:
        data_source = self._db.get(DataSource, mapping.data_source_id)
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

    def _record_failed_reprocess_job(
        self,
        mapping: MetricMapping,
        *,
        ctx: AuditContext,
        error: Exception,
    ) -> IngestionJob:
        now = datetime.now(timezone.utc)
        job = IngestionJob(
            data_source_id=mapping.data_source_id,
            status="failed",
            current_step="remap_metric",
            error_message=str(error),
            error_detail={
                "code": "remap_metric_reprocess_failed",
                "mapping_id": str(mapping.id),
                "data_source_id": str(mapping.data_source_id),
                "column_name": mapping.column_name,
            },
            started_at=now,
            completed_at=now,
            actor=ctx.actor_name,
        )
        self._db.add(job)
        self._db.flush()
        log_event(
            self._db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type="ingestion_job",
            target_id=str(job.id),
            after=self._job_snapshot(job),
        )
        return job

    def _record_action(
        self,
        *,
        action_type: str,
        status: str = "applied",
        ctx: AuditContext,
        reason: str | None,
        note: str | None,
        measurements: list[Measurement],
        before_state: CurationBeforeState,
        after_state: CurationAfterState,
        selection_query: Mapping[str, JsonValue] | None = None,
        reversed_action_id: UUID | None = None,
        audit_metadata_extra: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        affected_ids = [str(measurement.id) for measurement in measurements]
        run_ids = sorted({
            str(measurement.run_id)
            for measurement in measurements
            if measurement.run_id is not None
        })
        file_ids = sorted({
            str(measurement.file_id)
            for measurement in measurements
            if measurement.file_id is not None
        })
        audit_target_metadata: dict[str, JsonValue] = {
            "measurement_count": len(affected_ids),
            "measurement_ids": affected_ids,
            "action_type": action_type,
            "run_ids": run_ids,
            "file_ids": file_ids,
        }
        if audit_metadata_extra:
            audit_target_metadata.update(dict(audit_metadata_extra))
        action = CurationAction(
            action_type=action_type,
            status=status,
            actor=ctx.actor_name,
            reason=reason,
            note=note,
            affected_measurement_ids=affected_ids,
            selection_query=dict(selection_query) if selection_query is not None else None,
            before_state=dict(before_state),
            after_state=dict(after_state),
            audit_target_metadata=audit_target_metadata,
            reversed_action_id=reversed_action_id,
        )
        self._db.add(action)
        self._db.flush()
        audit_written = log_event(
            self._db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type="curation_action",
            target_id=str(action.id),
            before=dict(before_state),
            after={
                **after_state,
                "curation_action": {
                    "id": str(action.id),
                    "action_type": action.action_type,
                    "status": action.status,
                    "reason": action.reason,
                    "note": action.note,
                    "reversed_action_id": (
                        str(action.reversed_action_id)
                        if action.reversed_action_id is not None
                        else None
                    ),
                },
            },
        )
        if not audit_written:
            raise RuntimeError("Curation action audit log write failed")
        return action

    def _remap_loaded_mapping(
        self,
        mapping: MetricMapping,
        *,
        ctx: AuditContext,
        reason: str,
        measurement_type_code: str,
        unit_id: str | UUID | None,
        unit_symbol: str | None,
        clear_unit: bool,
        confirm_mapping: bool,
        selection_query: Mapping[str, JsonValue],
    ) -> CurationAction:
        self._validate_unit_selector(unit_id, unit_symbol, clear_unit)
        target_metric = self._load_metric_by_code(measurement_type_code)
        target_unit = self._resolve_unit(unit_id, unit_symbol)
        before_mapping = self._mapping_state(mapping)
        before_counts = self._mapping_counts(mapping)
        requested: RequestedMapping = {
            "measurement_type_code": measurement_type_code,
            "measurement_type_id": str(target_metric.id),
            "unit_id": str(target_unit.id) if target_unit is not None else None,
            "unit_symbol": target_unit.symbol if target_unit is not None else None,
            "clear_unit": clear_unit,
            "confirm_mapping": confirm_mapping,
        }
        if not confirm_mapping and not mapping.is_confirmed:
            raise CurationValidationError(
                "remap_metric requires a confirmed mapping for reprocess"
            )

        try:
            with self._transaction():
                self._apply_remap(
                    mapping,
                    target_metric=target_metric,
                    target_unit=target_unit,
                    clear_unit=clear_unit,
                    confirm_mapping=confirm_mapping,
                )
                self._db.flush()
                job = IngestionPipeline(self._db).reprocess(
                    str(mapping.data_source_id),
                    actor=ctx.actor_name,
                    ctx=ctx,
                )
                after_mapping = self._mapping_state(mapping)
                after_counts = self._mapping_counts(mapping)
                before_state: RemapBeforeState = {
                    "mapping": before_mapping,
                    "affected_counts": before_counts,
                }
                after_state: RemapAppliedAfterState = {
                    "mapping": after_mapping,
                    "requested_mapping": requested,
                    "affected_counts": after_counts,
                    "reprocess_job": self._job_snapshot(job),
                }
                action = self._record_action(
                    action_type="remap_metric",
                    ctx=ctx,
                    reason=reason,
                    note=None,
                    measurements=[],
                    before_state=before_state,
                    after_state=after_state,
                    selection_query=selection_query,
                    audit_metadata_extra=self._remap_audit_metadata(
                        mapping,
                        job_id=str(job.id),
                        job_status=job.status,
                        affected_counts=after_counts,
                    ),
                )
                return action
        except Exception as exc:
            self._db.rollback()
            self._restore_mapping_state(mapping, before_mapping)
            failed_job = self._record_failed_reprocess_job(
                mapping,
                ctx=ctx,
                error=exc,
            )
            error: ErrorSnapshot = {
                "type": type(exc).__name__,
                "message": str(exc),
            }
            failed_before_state: RemapBeforeState = {
                "mapping": before_mapping,
                "affected_counts": before_counts,
            }
            failed_after_state: RemapFailedAfterState = {
                "mapping": before_mapping,
                "requested_mapping": requested,
                "reprocess_job": self._job_snapshot(failed_job),
                "error": error,
            }
            failed_action = self._record_action(
                action_type="remap_metric",
                status="failed",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=[],
                before_state=failed_before_state,
                after_state=failed_after_state,
                selection_query=selection_query,
                audit_metadata_extra=self._remap_audit_metadata(
                    mapping,
                    job_id=str(failed_job.id),
                    job_status=failed_job.status,
                    affected_counts=before_counts,
                ),
            )
            raise RemapMetricError(
                f"remap_metric failed during reprocess: {exc}",
                failed_action,
            ) from exc

    def _reverse_remap_metric(
        self,
        action: CurationAction,
        *,
        ctx: AuditContext,
        reason: str,
    ) -> CurationAction:
        before_mapping = cast(
            MappingSnapshot | None,
            (action.before_state or {}).get("mapping"),
        )
        if not before_mapping:
            raise CurationValidationError(
                f"CurationAction {action.id} has no reversible mapping state"
            )
        mapping = self._load_mapping(before_mapping["id"])

        current_mapping = self._mapping_state(mapping)
        try:
            with self._transaction():
                self._restore_mapping_state(mapping, before_mapping)
                self._db.flush()
                job = IngestionPipeline(self._db).reprocess(
                    str(mapping.data_source_id),
                    actor=ctx.actor_name,
                    ctx=ctx,
                )
                restored_mapping = self._mapping_state(mapping)
                after_counts = self._mapping_counts(mapping)
                before_state: ReverseRemapBeforeState = {"mapping": current_mapping}
                after_state: ReverseRemapAppliedAfterState = {
                    "mapping": restored_mapping,
                    "affected_counts": after_counts,
                    "reprocess_job": self._job_snapshot(job),
                }
                reversal = self._record_action(
                    action_type="reverse_action",
                    ctx=ctx,
                    reason=reason,
                    note=None,
                    measurements=[],
                    before_state=before_state,
                    after_state=after_state,
                    reversed_action_id=action.id,
                    audit_metadata_extra=self._remap_audit_metadata(
                        mapping,
                        job_id=str(job.id),
                        job_status=job.status,
                        affected_counts=after_counts,
                    ),
                )
                action.status = "reversed"
                action.reversed_by_action_id = reversal.id
                self._db.flush()
                return reversal
        except Exception as exc:
            self._db.rollback()
            self._restore_mapping_state(mapping, current_mapping)
            failed_job = self._record_failed_reprocess_job(
                mapping,
                ctx=ctx,
                error=exc,
            )
            error: ErrorSnapshot = {
                "type": type(exc).__name__,
                "message": str(exc),
            }
            failed_before_state: ReverseRemapBeforeState = {"mapping": current_mapping}
            failed_after_state: ReverseRemapFailedAfterState = {
                "mapping": current_mapping,
                "target_mapping": before_mapping,
                "reprocess_job": self._job_snapshot(failed_job),
                "error": error,
            }
            failed_reversal = self._record_action(
                action_type="reverse_action",
                status="failed",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=[],
                before_state=failed_before_state,
                after_state=failed_after_state,
                reversed_action_id=action.id,
                audit_metadata_extra=self._remap_audit_metadata(
                    mapping,
                    job_id=str(failed_job.id),
                    job_status=failed_job.status,
                    affected_counts=self._mapping_counts(mapping),
                ),
            )
            raise RemapMetricError(
                f"reverse remap_metric failed during reprocess: {exc}",
                failed_reversal,
            ) from exc

    def _load_measurements(self, measurement_ids: Iterable[str | UUID]) -> list[Measurement]:
        ids = list(dict.fromkeys(
            self._coerce_uuid(measurement_id) for measurement_id in measurement_ids
        ))
        if not ids:
            raise CurationValidationError("at least one measurement_id is required")

        measurements = []
        for measurement_id in ids:
            measurement = self._db.get(Measurement, measurement_id)
            if measurement is None:
                raise CurationNotFoundError("Measurement", str(measurement_id))
            measurements.append(measurement)
        return measurements

    def _transaction(self):
        if hasattr(self._db, "begin_nested"):
            return self._db.begin_nested()
        return nullcontext()

    def _restore_measurement_snapshot(
        self,
        measurement: Measurement,
        snapshot: MeasurementSnapshot,
    ) -> None:
        measurement.quality = snapshot["quality"]
        measurement.value_numeric = snapshot.get("value_numeric")
        measurement.value_text = snapshot.get("value_text")
        value_json = snapshot.get("value_json")
        if value_json is None:
            self._clear_value_field(measurement, "value_json")
        else:
            measurement.value_json = value_json
        measurement.measurement_metadata = snapshot.get("measurement_metadata")

    def _clear_value_field(self, measurement: Measurement, field: str) -> None:
        if field == "value_json":
            if measurement.value_json is not None:
                measurement.value_json = null()
            return
        setattr(measurement, field, None)

    def _coerce_uuid(self, value: str | UUID) -> UUID:
        return value if isinstance(value, UUID) else UUID(str(value))
