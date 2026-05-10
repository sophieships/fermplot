"""Curated measurement correction service."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy import null
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Null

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
from app.services.audit import log_event, resolve_audit_actor_name
from app.services.ingestion_pipeline import IngestionPipeline

_UNSET = object()
_MUTATING_ACTIONS = frozenset(
    {"mark_invalid", "mark_suspect", "restore_quality", "edit_value"}
)


class RemapMetricError(ValueError):
    """Raised when remap_metric records a failed action."""

    def __init__(self, message: str, action: CurationAction):
        super().__init__(message)
        self.action = action


class CorrectionService:
    """Apply and journal user-facing corrections to curated measurements."""

    def __init__(self, db: Session):
        self._db = db

    def mark_invalid(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        reason: str,
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Mark curated measurements as bad."""
        return self._apply_quality_action(
            "mark_invalid",
            measurement_ids,
            quality="bad",
            actor=actor,
            reason=reason,
            request=request,
            selection_query=selection_query,
        )

    def mark_suspect(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        reason: str,
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Mark curated measurements as suspect."""
        return self._apply_quality_action(
            "mark_suspect",
            measurement_ids,
            quality="suspect",
            actor=actor,
            reason=reason,
            request=request,
            selection_query=selection_query,
        )

    def restore_quality(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        reason: str,
        quality: str = "good",
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Restore curated measurements to a valid quality value."""
        return self._apply_quality_action(
            "restore_quality",
            measurement_ids,
            quality=quality,
            actor=actor,
            reason=reason,
            request=request,
            selection_query=selection_query,
        )

    def add_deviation_note(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        actor: object,
        note: str,
        reason: str | None = None,
        request: Request | None = None,
        selection_query: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        """Record a note without mutating curated measurement values."""
        measurements = self._load_measurements(measurement_ids)
        with self._transaction():
            snapshots = [self._measurement_snapshot(measurement) for measurement in measurements]
            return self._record_action(
                action_type="add_deviation_note",
                actor=actor,
                reason=reason,
                note=note,
                measurements=measurements,
                before_state={"measurements": snapshots},
                after_state={"measurements": snapshots},
                request=request,
                selection_query=selection_query,
            )

    def edit_value(
        self,
        measurement_id: str | UUID,
        *,
        actor: object,
        reason: str,
        value_numeric: float | None | object = _UNSET,
        value_text: str | None | object = _UNSET,
        value_json: Mapping[str, Any] | list[Any] | None | object = _UNSET,
        request: Request | None = None,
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
            raise ValueError("edit_value requires at least one value field")
        non_null_updates = [
            field for field, value in updates.items() if value is not None
        ]
        if len(non_null_updates) != 1:
            raise ValueError("edit_value requires exactly one non-null value field")

        measurement = self._load_measurements([measurement_id])[0]
        with self._transaction():
            before = [self._measurement_snapshot(measurement)]
            target_field = non_null_updates[0]
            for field in ("value_numeric", "value_text", "value_json"):
                if field == target_field:
                    setattr(measurement, field, updates[field])
                else:
                    self._clear_value_field(measurement, field)
            after = [self._measurement_snapshot(measurement)]
            return self._record_action(
                action_type="edit_value",
                actor=actor,
                reason=reason,
                note=None,
                measurements=[measurement],
                before_state={"measurements": before},
                after_state={"measurements": after},
                request=request,
            )

    def remap_metric(
        self,
        mapping_id: str | UUID,
        *,
        actor: object,
        reason: str,
        measurement_type_code: str,
        unit_id: str | UUID | None = None,
        unit_symbol: str | None = None,
        clear_unit: bool = False,
        confirm_mapping: bool = True,
        request: Request | None = None,
    ) -> CurationAction:
        """Remap one persisted MetricMapping and reprocess its data source."""
        mapping = self._load_mapping(mapping_id)
        return self._remap_loaded_mapping(
            mapping,
            actor=actor,
            reason=reason,
            measurement_type_code=measurement_type_code,
            unit_id=unit_id,
            unit_symbol=unit_symbol,
            clear_unit=clear_unit,
            confirm_mapping=confirm_mapping,
            request=request,
            selection_query={"metric_mapping_id": str(mapping.id)},
        )

    def remap_data_source_column(
        self,
        data_source_id: str | UUID,
        column_name: str,
        *,
        actor: object,
        reason: str,
        measurement_type_code: str,
        unit_id: str | UUID | None = None,
        unit_symbol: str | None = None,
        clear_unit: bool = False,
        confirm_mapping: bool = True,
        request: Request | None = None,
    ) -> CurationAction:
        """Remap the persisted MetricMapping for a data-source column."""
        mapping = self._load_mapping_for_column(data_source_id, column_name)
        return self._remap_loaded_mapping(
            mapping,
            actor=actor,
            reason=reason,
            measurement_type_code=measurement_type_code,
            unit_id=unit_id,
            unit_symbol=unit_symbol,
            clear_unit=clear_unit,
            confirm_mapping=confirm_mapping,
            request=request,
            selection_query={
                "data_source_id": str(mapping.data_source_id),
                "column_name": mapping.column_name,
            },
        )

    def reverse_action(
        self,
        action_id: str | UUID,
        *,
        actor: object,
        reason: str,
        request: Request | None = None,
    ) -> CurationAction:
        """Reverse a prior correction by restoring its recorded before-state."""
        action = self._db.get(CurationAction, self._coerce_uuid(action_id))
        if action is None:
            raise ValueError(f"CurationAction {action_id} not found")
        if action.action_type == "reverse_action":
            raise ValueError("reverse_action records cannot be reversed")
        if action.status != "applied":
            raise ValueError(f"CurationAction {action_id} is not applied")
        if action.action_type == "remap_metric":
            return self._reverse_remap_metric(
                action,
                actor=actor,
                reason=reason,
                request=request,
            )

        snapshots = (action.before_state or {}).get("measurements", [])
        if action.action_type in _MUTATING_ACTIONS and not snapshots:
            raise ValueError(
                f"CurationAction {action_id} has no reversible measurement state"
            )
        measurement_ids = [snapshot["id"] for snapshot in snapshots]
        measurements = self._load_measurements(measurement_ids) if measurement_ids else []
        with self._transaction():
            before = [self._measurement_snapshot(measurement) for measurement in measurements]

            measurement_map = {str(measurement.id): measurement for measurement in measurements}
            for snapshot in snapshots:
                measurement = measurement_map.get(snapshot["id"])
                if measurement is not None:
                    self._restore_measurement_snapshot(measurement, snapshot)

            after = [self._measurement_snapshot(measurement) for measurement in measurements]
            reversal = self._record_action(
                action_type="reverse_action",
                actor=actor,
                reason=reason,
                note=None,
                measurements=measurements,
                before_state={"measurements": before},
                after_state={"measurements": after},
                request=request,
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
        actor: object,
        reason: str,
        request: Request | None,
        selection_query: Mapping[str, Any] | None,
    ) -> CurationAction:
        validate_quality_value(quality)
        measurements = self._load_measurements(measurement_ids)
        with self._transaction():
            before = [self._measurement_snapshot(measurement) for measurement in measurements]
            for measurement in measurements:
                measurement.quality = quality
            after = [self._measurement_snapshot(measurement) for measurement in measurements]
            return self._record_action(
                action_type=action_type,
                actor=actor,
                reason=reason,
                note=None,
                measurements=measurements,
                before_state={"measurements": before},
                after_state={"measurements": after},
                request=request,
                selection_query=selection_query,
            )

    def _load_mapping(self, mapping_id: str | UUID) -> MetricMapping:
        mapping = self._db.get(MetricMapping, self._coerce_uuid(mapping_id))
        if mapping is None:
            raise ValueError(f"MetricMapping {mapping_id} not found")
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
            raise ValueError(
                f"MetricMapping for data source {data_source_id} column {column_name!r}"
                " not found"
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
            raise ValueError(f"Active metric {code!r} not found")
        return metric

    def _resolve_unit(
        self,
        unit_id: str | UUID | None,
        unit_symbol: str | None,
    ) -> Unit | None:
        if unit_id is not None:
            unit = self._db.get(Unit, self._coerce_uuid(unit_id))
            if unit is None:
                raise ValueError(f"Unit {unit_id} not found")
            return unit
        if unit_symbol is not None:
            unit = self._db.query(Unit).filter(Unit.symbol == unit_symbol).first()
            if unit is None:
                raise ValueError(f"Unit {unit_symbol!r} not found")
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
            raise ValueError("Use only one of unit_id, unit_symbol, or clear_unit")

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
            raise ValueError("remap_metric requires a confirmed mapping for reprocess")

    def _mapping_snapshot(self, mapping: MetricMapping) -> dict[str, Any]:
        metric = self._db.get(MeasurementType, mapping.measurement_type_id)
        unit = self._db.get(Unit, mapping.unit_id) if mapping.unit_id else None
        return {
            "id": str(mapping.id),
            "data_source_id": str(mapping.data_source_id),
            "column_name": mapping.column_name,
            "measurement_type_id": str(mapping.measurement_type_id),
            "measurement_type_code": metric.code if metric else None,
            "unit_id": str(mapping.unit_id) if mapping.unit_id else None,
            "unit_symbol": unit.symbol if unit else None,
            "resolution_method": mapping.resolution_method,
            "confidence": mapping.confidence,
            "candidates": mapping.candidates_json or [],
            "is_confirmed": mapping.is_confirmed,
        }

    def _restore_mapping_snapshot(
        self,
        mapping: MetricMapping,
        snapshot: Mapping[str, Any],
    ) -> None:
        mapping.measurement_type_id = self._coerce_uuid(snapshot["measurement_type_id"])
        unit_id = snapshot.get("unit_id")
        mapping.unit_id = self._coerce_uuid(unit_id) if unit_id else None
        mapping.resolution_method = snapshot["resolution_method"]
        mapping.confidence = snapshot["confidence"]
        mapping.candidates_json = snapshot.get("candidates") or []
        mapping.is_confirmed = snapshot["is_confirmed"]

    def _mapping_counts(self, mapping: MetricMapping) -> dict[str, int]:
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

    def _job_snapshot(self, job: object) -> dict[str, Any]:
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
        affected_counts: Mapping[str, int],
    ) -> dict[str, Any]:
        data_source = self._db.get(DataSource, mapping.data_source_id)
        return {
            "mapping_id": str(mapping.id),
            "data_source_id": str(mapping.data_source_id),
            "column_name": mapping.column_name,
            "run_ids": [str(data_source.run_id)] if data_source else [],
            "reprocess_job_id": job_id,
            "reprocess_job_status": job_status,
            "affected_counts": dict(affected_counts),
        }

    def _record_failed_reprocess_job(
        self,
        mapping: MetricMapping,
        *,
        actor: str,
        error: Exception,
        request: Request | None,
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
            actor=actor,
        )
        self._db.add(job)
        self._db.flush()
        log_event(
            self._db,
            actor=actor,
            action=AuditAction.CREATE,
            target_type="ingestion_job",
            target_id=str(job.id),
            after=self._job_snapshot(job),
            request=request,
        )
        return job

    def _record_action(
        self,
        *,
        action_type: str,
        status: str = "applied",
        actor: object,
        reason: str | None,
        note: str | None,
        measurements: list[Measurement],
        before_state: dict[str, Any],
        after_state: dict[str, Any],
        request: Request | None,
        selection_query: Mapping[str, Any] | None = None,
        reversed_action_id: UUID | None = None,
        audit_metadata_extra: Mapping[str, Any] | None = None,
    ) -> CurationAction:
        actor_name = resolve_audit_actor_name(actor, context="curation")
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
        audit_target_metadata = {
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
            actor=actor_name,
            reason=reason,
            note=note,
            affected_measurement_ids=affected_ids,
            selection_query=dict(selection_query) if selection_query is not None else None,
            before_state=before_state,
            after_state=after_state,
            audit_target_metadata=audit_target_metadata,
            reversed_action_id=reversed_action_id,
        )
        self._db.add(action)
        self._db.flush()
        audit_written = log_event(
            self._db,
            actor=actor_name,
            action=AuditAction.CREATE,
            target_type="curation_action",
            target_id=str(action.id),
            before=before_state,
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
            request=request,
        )
        if not audit_written:
            raise RuntimeError("Curation action audit log write failed")
        return action

    def _remap_loaded_mapping(
        self,
        mapping: MetricMapping,
        *,
        actor: object,
        reason: str,
        measurement_type_code: str,
        unit_id: str | UUID | None,
        unit_symbol: str | None,
        clear_unit: bool,
        confirm_mapping: bool,
        request: Request | None,
        selection_query: Mapping[str, Any],
    ) -> CurationAction:
        self._validate_unit_selector(unit_id, unit_symbol, clear_unit)
        actor_name = resolve_audit_actor_name(actor, context="curation")
        target_metric = self._load_metric_by_code(measurement_type_code)
        target_unit = self._resolve_unit(unit_id, unit_symbol)
        before_mapping = self._mapping_snapshot(mapping)
        before_counts = self._mapping_counts(mapping)
        requested = {
            "measurement_type_code": measurement_type_code,
            "measurement_type_id": str(target_metric.id),
            "unit_id": str(target_unit.id) if target_unit is not None else None,
            "unit_symbol": target_unit.symbol if target_unit is not None else None,
            "clear_unit": clear_unit,
            "confirm_mapping": confirm_mapping,
        }
        if not confirm_mapping and not mapping.is_confirmed:
            raise ValueError("remap_metric requires a confirmed mapping for reprocess")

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
                    actor=actor_name,
                    request=request,
                )
                after_mapping = self._mapping_snapshot(mapping)
                after_counts = self._mapping_counts(mapping)
                action = self._record_action(
                    action_type="remap_metric",
                    actor=actor_name,
                    reason=reason,
                    note=None,
                    measurements=[],
                    before_state={
                        "mapping": before_mapping,
                        "affected_counts": before_counts,
                    },
                    after_state={
                        "mapping": after_mapping,
                        "requested_mapping": requested,
                        "affected_counts": after_counts,
                        "reprocess_job": self._job_snapshot(job),
                    },
                    request=request,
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
            self._restore_mapping_snapshot(mapping, before_mapping)
            failed_job = self._record_failed_reprocess_job(
                mapping,
                actor=actor_name,
                error=exc,
                request=request,
            )
            failed_action = self._record_action(
                action_type="remap_metric",
                status="failed",
                actor=actor_name,
                reason=reason,
                note=None,
                measurements=[],
                before_state={
                    "mapping": before_mapping,
                    "affected_counts": before_counts,
                },
                after_state={
                    "mapping": before_mapping,
                    "requested_mapping": requested,
                    "reprocess_job": self._job_snapshot(failed_job),
                    "error": {
                        "type": type(exc).__name__,
                        "message": str(exc),
                    },
                },
                request=request,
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
        actor: object,
        reason: str,
        request: Request | None,
    ) -> CurationAction:
        before_mapping = (action.before_state or {}).get("mapping")
        if not before_mapping:
            raise ValueError(
                f"CurationAction {action.id} has no reversible mapping state"
            )
        mapping = self._load_mapping(before_mapping["id"])
        actor_name = resolve_audit_actor_name(actor, context="curation")

        current_mapping = self._mapping_snapshot(mapping)
        try:
            with self._transaction():
                self._restore_mapping_snapshot(mapping, before_mapping)
                self._db.flush()
                job = IngestionPipeline(self._db).reprocess(
                    str(mapping.data_source_id),
                    actor=actor_name,
                    request=request,
                )
                restored_mapping = self._mapping_snapshot(mapping)
                after_counts = self._mapping_counts(mapping)
                reversal = self._record_action(
                    action_type="reverse_action",
                    actor=actor_name,
                    reason=reason,
                    note=None,
                    measurements=[],
                    before_state={"mapping": current_mapping},
                    after_state={
                        "mapping": restored_mapping,
                        "affected_counts": after_counts,
                        "reprocess_job": self._job_snapshot(job),
                    },
                    request=request,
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
            self._restore_mapping_snapshot(mapping, current_mapping)
            failed_job = self._record_failed_reprocess_job(
                mapping,
                actor=actor_name,
                error=exc,
                request=request,
            )
            failed_reversal = self._record_action(
                action_type="reverse_action",
                status="failed",
                actor=actor_name,
                reason=reason,
                note=None,
                measurements=[],
                before_state={"mapping": current_mapping},
                after_state={
                    "mapping": current_mapping,
                    "target_mapping": before_mapping,
                    "reprocess_job": self._job_snapshot(failed_job),
                    "error": {
                        "type": type(exc).__name__,
                        "message": str(exc),
                    },
                },
                request=request,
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
            raise ValueError("at least one measurement_id is required")

        measurements = []
        for measurement_id in ids:
            measurement = self._db.get(Measurement, measurement_id)
            if measurement is None:
                raise ValueError(f"Measurement {measurement_id} not found")
            measurements.append(measurement)
        return measurements

    def _transaction(self):
        if hasattr(self._db, "begin_nested"):
            return self._db.begin_nested()
        return nullcontext()

    def _measurement_snapshot(self, measurement: Measurement) -> dict[str, Any]:
        return {
            "id": str(measurement.id),
            "quality": measurement.quality,
            "value_numeric": measurement.value_numeric,
            "value_text": measurement.value_text,
            "value_json": (
                None if isinstance(measurement.value_json, Null) else measurement.value_json
            ),
            "measurement_metadata": measurement.measurement_metadata,
        }

    def _restore_measurement_snapshot(
        self,
        measurement: Measurement,
        snapshot: Mapping[str, Any],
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
