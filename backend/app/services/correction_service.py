"""Curated measurement correction service."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import nullcontext
from typing import cast
from uuid import UUID

from sqlalchemy import null
from sqlalchemy.orm import Session

from app.core.auth import workspace_enforcement_enabled
from app.core.quality import validate_quality_value
from app.models.domain import (
    CurationAction,
    Measurement,
    DataSource,
    MeasurementNormalized,
    MeasurementRaw,
    MetricMapping,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    JsonValue,
    MeasurementListState,
    MeasurementSnapshot,
    measurement_snapshot,
)
from app.services.curation.actions import record_curation_action
from app.services.curation_target_identity import measurement_target_identities
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.services.curation_replay import resolve_current_measurement_targets
from app.services.ingestion_pipeline import IngestionPipeline
from app.workers.ingestion import (
    IngestionWorker,
    enqueue_remap_metric_job,
    enqueue_reverse_remap_job,
)

_UNSET = object()
_MUTATING_ACTIONS = frozenset({"mark_invalid", "mark_suspect", "restore_quality", "edit_value"})
__all__ = ["CorrectionService", "RemapMetricError"]


class CorrectionService:
    """Apply and journal user-facing corrections to curated measurements."""

    def __init__(
        self,
        db: Session,
        *,
        workspace_id: UUID | None = None,
    ):
        self._db = db
        if workspace_enforcement_enabled() and workspace_id is None:
            raise CurationValidationError("Workspace context is required for curation")
        self._workspace_id = workspace_id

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
            return record_curation_action(
                self._db,
                action_type="add_deviation_note",
                ctx=ctx,
                reason=reason,
                note=note,
                measurements=measurements,
                before_state=state,
                after_state=state,
                selection_query=selection_query,
                workspace_id=self._workspace_id,
                log_event_fn=log_event,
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
            raise CurationValidationError("edit_value requires at least one value field")
        non_null_updates = [field for field, value in updates.items() if value is not None]
        if len(non_null_updates) != 1:
            raise CurationValidationError("edit_value requires exactly one non-null value field")

        measurement = self._load_measurements(
            [measurement_id],
            lock_data_sources=True,
        )[0]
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
            return record_curation_action(
                self._db,
                action_type="edit_value",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=[measurement],
                target_identity=measurement_target_identities(
                    self._db,
                    [measurement],
                ),
                before_state=before_state,
                after_state=after_state,
                audit_metadata_extra={
                    "changed_run_ids": self._changed_run_ids(
                        [measurement],
                        before,
                        after,
                    )
                },
                workspace_id=self._workspace_id,
                log_event_fn=log_event,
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
        job = enqueue_remap_metric_job(
            self._db,
            mapping=mapping,
            actor=ctx.actor_name,
            reason=reason,
            measurement_type_code=measurement_type_code,
            unit_id=unit_id,
            unit_symbol=unit_symbol,
            clear_unit=clear_unit,
            confirm_mapping=confirm_mapping,
            selection_query={"metric_mapping_id": str(mapping.id)},
            workspace_id=self._workspace_id,
        )
        action = IngestionWorker(self._db, pipeline_cls=IngestionPipeline).run_synchronous_remap(
            job,
            actor=ctx.actor_name,
            ctx=ctx,
        )
        return cast(CurationAction, action)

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
        job = enqueue_remap_metric_job(
            self._db,
            mapping=mapping,
            actor=ctx.actor_name,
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
            workspace_id=self._workspace_id,
        )
        action = IngestionWorker(self._db, pipeline_cls=IngestionPipeline).run_synchronous_remap(
            job,
            actor=ctx.actor_name,
            ctx=ctx,
        )
        return cast(CurationAction, action)

    def reverse_action(
        self,
        action_id: str | UUID,
        *,
        ctx: AuditContext,
        reason: str,
    ) -> CurationAction:
        """Reverse a prior correction by restoring its recorded before-state."""
        action = (
            self._db.get(CurationAction, self._coerce_uuid(action_id))
            if not workspace_enforcement_enabled()
            else (
                self._db.query(CurationAction)
                .filter(
                    CurationAction.id == self._coerce_uuid(action_id),
                    CurationAction.workspace_id == self._workspace_id,
                )
                .first()
            )
        )
        if action is None:
            raise CurationNotFoundError("CurationAction", str(action_id))
        self._adopt_workspace(action.workspace_id, target="CurationAction")
        if action.action_type == "reverse_action":
            raise CurationConflictError("reverse_action records cannot be reversed")
        if action.status != "applied":
            raise CurationConflictError(f"CurationAction {action_id} is not applied")
        if action.action_type == "remap_metric":
            job = enqueue_reverse_remap_job(
                self._db,
                action=action,
                actor=ctx.actor_name,
                reason=reason,
                workspace_id=self._workspace_id,
            )
            worker = IngestionWorker(self._db, pipeline_cls=IngestionPipeline)
            reversal = worker.run_synchronous_remap(
                job,
                actor=ctx.actor_name,
                ctx=ctx,
            )
            return cast(CurationAction, reversal)

        snapshots = cast(
            list[MeasurementSnapshot],
            (action.before_state or {}).get("measurements", []),
        )
        if action.action_type in _MUTATING_ACTIONS and not snapshots:
            raise CurationValidationError(
                f"CurationAction {action_id} has no reversible measurement state"
            )
        if action.action_type in _MUTATING_ACTIONS:
            target_identity = action.target_identity or []
            measurements = resolve_current_measurement_targets(
                self._db,
                identities=target_identity,
                workspace_id=action.workspace_id,
            )
            if len(measurements) != len(snapshots):
                raise CurationNotFoundError("Measurement", "stable correction targets")
        else:
            snapshots = []
            measurements = []
        with self._transaction():
            before = [measurement_snapshot(measurement) for measurement in measurements]

            for measurement, snapshot in zip(measurements, snapshots, strict=True):
                self._restore_measurement_snapshot(measurement, snapshot)

            after = [measurement_snapshot(measurement) for measurement in measurements]
            before_state: MeasurementListState = {"measurements": before}
            after_state: MeasurementListState = {"measurements": after}
            reversal = record_curation_action(
                self._db,
                action_type="reverse_action",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=measurements,
                target_identity=measurement_target_identities(
                    self._db,
                    measurements,
                ),
                before_state=before_state,
                after_state=after_state,
                reversed_action_id=action.id,
                audit_metadata_extra={
                    "changed_run_ids": self._changed_run_ids(
                        measurements,
                        before,
                        after,
                    )
                },
                workspace_id=self._workspace_id,
                log_event_fn=log_event,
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
        measurements = self._load_measurements(
            measurement_ids,
            lock_data_sources=True,
        )
        with self._transaction():
            before = [measurement_snapshot(measurement) for measurement in measurements]
            for measurement in measurements:
                measurement.quality = quality
            after = [measurement_snapshot(measurement) for measurement in measurements]
            before_state: MeasurementListState = {"measurements": before}
            after_state: MeasurementListState = {"measurements": after}
            return record_curation_action(
                self._db,
                action_type=action_type,
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=measurements,
                target_identity=measurement_target_identities(
                    self._db,
                    measurements,
                ),
                before_state=before_state,
                after_state=after_state,
                selection_query=selection_query,
                audit_metadata_extra={
                    "changed_run_ids": self._changed_run_ids(
                        measurements,
                        before,
                        after,
                    )
                },
                workspace_id=self._workspace_id,
                log_event_fn=log_event,
            )

    def _load_mapping(self, mapping_id: str | UUID) -> MetricMapping:
        mapping = self._load_scoped_mapping(
            MetricMapping.id == self._coerce_uuid(mapping_id)
        )
        if mapping is None:
            raise CurationNotFoundError("MetricMapping", str(mapping_id))
        return mapping

    def _changed_run_ids(
        self,
        measurements: list[Measurement],
        before: list[MeasurementSnapshot],
        after: list[MeasurementSnapshot],
    ) -> list[str]:
        """Return runs whose authoritative persisted measurement state changed."""
        return sorted(
            {
                str(measurement.run_id)
                for measurement, previous, current in zip(
                    measurements,
                    before,
                    after,
                    strict=True,
                )
                if previous != current and measurement.run_id is not None
            }
        )

    def _load_mapping_for_column(
        self,
        data_source_id: str | UUID,
        column_name: str,
    ) -> MetricMapping:
        mapping = self._load_scoped_mapping(
            MetricMapping.data_source_id == self._coerce_uuid(data_source_id),
            MetricMapping.column_name == column_name,
        )
        if mapping is None:
            raise CurationNotFoundError(
                "MetricMapping for data source",
                f"{data_source_id} column {column_name!r}",
            )
        return mapping

    def _load_measurements(
        self,
        measurement_ids: Iterable[str | UUID],
        *,
        lock_data_sources: bool = False,
    ) -> list[Measurement]:
        ids = list(
            dict.fromkeys(self._coerce_uuid(measurement_id) for measurement_id in measurement_ids)
        )
        if not ids:
            raise CurationValidationError("at least one measurement_id is required")
        if lock_data_sources:
            self._lock_measurement_data_sources(ids)

        if workspace_enforcement_enabled():
            rows = (
                self._db.query(Measurement)
                .filter(
                    Measurement.id.in_(ids),
                    Measurement.workspace_id == self._workspace_id,
                )
                .all()
            )
            rows_by_id = {row.id: row for row in rows}
            if len(rows_by_id) != len(ids):
                raise CurationNotFoundError("Measurement", "selection")
            measurements = [rows_by_id[measurement_id] for measurement_id in ids]
        else:
            measurements = []
            for measurement_id in ids:
                measurement = self._db.get(Measurement, measurement_id)
                if measurement is None:
                    raise CurationNotFoundError("Measurement", str(measurement_id))
                measurements.append(measurement)
        self._adopt_measurement_workspace(measurements)
        return measurements

    def _lock_measurement_data_sources(self, measurement_ids: list[UUID]) -> None:
        query = (
            self._db.query(DataSource)
            .join(
                MeasurementRaw,
                MeasurementRaw.data_source_id == DataSource.id,
            )
            .join(
                MeasurementNormalized,
                MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
            )
            .join(
                Measurement,
                Measurement.normalized_measurement_id == MeasurementNormalized.id,
            )
            .filter(Measurement.id.in_(measurement_ids))
            .order_by(DataSource.id)
        )
        if workspace_enforcement_enabled():
            query = query.filter(DataSource.workspace_id == self._workspace_id)
        query.with_for_update(read=True, of=DataSource).all()

    def _load_scoped_mapping(self, *filters) -> MetricMapping | None:
        query = self._db.query(MetricMapping)
        if workspace_enforcement_enabled():
            query = query.join(
                DataSource,
                MetricMapping.data_source_id == DataSource.id,
            ).filter(DataSource.workspace_id == self._workspace_id)
        mapping = query.filter(*filters).first()
        if mapping is None:
            return None
        source = self._db.get(DataSource, mapping.data_source_id)
        if source is None:
            raise CurationNotFoundError("DataSource", str(mapping.data_source_id))
        self._adopt_workspace(source.workspace_id, target="DataSource")
        return mapping

    def _adopt_measurement_workspace(
        self,
        measurements: list[Measurement],
    ) -> None:
        workspace_ids = {measurement.workspace_id for measurement in measurements}
        if None in workspace_ids or len(workspace_ids) != 1:
            raise CurationValidationError(
                "Curation measurements must have one workspace owner"
            )
        self._adopt_workspace(
            next(iter(workspace_ids)),
            target="Measurement selection",
        )

    def _adopt_workspace(
        self,
        workspace_id: UUID | None,
        *,
        target: str,
    ) -> None:
        if workspace_id is None:
            raise CurationValidationError(f"{target} has no workspace owner")
        if self._workspace_id is None:
            self._workspace_id = workspace_id
            return
        if self._workspace_id != workspace_id:
            if workspace_enforcement_enabled():
                raise CurationNotFoundError(target, "selection")
            raise CurationValidationError(
                "Curation targets must belong to one workspace"
            )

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
