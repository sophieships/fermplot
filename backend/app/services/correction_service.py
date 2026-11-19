"""Curated measurement correction service."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.quality import validate_quality_value
from app.models.domain import CurationAction, DataSource, IngestionJob, MetricMapping
from app.services.audit import log_event, savepoint
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    JsonValue,
    MeasurementListState,
    MeasurementSnapshot,
    coerce_uuid,
)
from app.services.curation.actions import record_curation_action
from app.services.curation.points import CurationPoint, lock_cell_sources, read_points
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from app.services.curation.reversal_targets import reversal_targets
from app.services.curation_target_identity import SourceCell
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
)
from app.services.point_overrides import sets_quality, sets_value, write_point_overrides
from app.workers.ingestion import enqueue_remap_metric_job, enqueue_reverse_remap_job

class CorrectionService:
    """Apply and journal user-facing corrections to stored points."""

    def __init__(
        self,
        db: Session,
        *,
        workspace_id: UUID | None = None,
    ):
        self._db = db
        if workspace_id is None:
            raise CurationValidationError("Workspace context is required for curation")
        self._workspace_id = workspace_id

    def mark_invalid(
        self,
        cells: Iterable[SourceCell],
        *,
        ctx: AuditContext,
        reason: str,
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Mark points as bad."""
        return self._apply_quality_action(
            "mark_invalid",
            cells,
            quality="bad",
            ctx=ctx,
            reason=reason,
            selection_query=selection_query,
        )

    def mark_suspect(
        self,
        cells: Iterable[SourceCell],
        *,
        ctx: AuditContext,
        reason: str,
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Mark points as suspect."""
        return self._apply_quality_action(
            "mark_suspect",
            cells,
            quality="suspect",
            ctx=ctx,
            reason=reason,
            selection_query=selection_query,
        )

    def restore_quality(
        self,
        cells: Iterable[SourceCell],
        *,
        ctx: AuditContext,
        reason: str,
        quality: str = "good",
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Restore points to a valid quality value."""
        return self._apply_quality_action(
            "restore_quality",
            cells,
            quality=quality,
            ctx=ctx,
            reason=reason,
            selection_query=selection_query,
        )

    def add_deviation_note(
        self,
        cells: Iterable[SourceCell],
        *,
        ctx: AuditContext,
        note: str,
        reason: str | None = None,
        selection_query: Mapping[str, JsonValue] | None = None,
    ) -> CurationAction:
        """Record a note on points without changing them."""
        points = self._load_points(cells)
        with savepoint(self._db):
            state: MeasurementListState = {
                "measurements": [point.snapshot() for point in points]
            }
            return record_curation_action(
                self._db,
                action_type="add_deviation_note",
                ctx=ctx,
                reason=reason,
                note=note,
                points=points,
                before_state=state,
                after_state=state,
                selection_query=selection_query,
                workspace_id=self._workspace_id,
                log_event_fn=log_event,
            )

    def edit_value(
        self,
        cell: SourceCell,
        *,
        ctx: AuditContext,
        reason: str,
        value_numeric: float,
        measurement_type_id: UUID,
        unit: str | None,
    ) -> CurationAction:
        """Set the value of one point that holds a number.

        Args:
            cell: Source cell of the point.
            ctx: Who makes the edit.
            reason: Why the value is edited.
            value_numeric: The new value, in the unit the caller read for the point.
            measurement_type_id: Metric the caller read for the point.
            unit: Unit symbol the caller read for the point.

        Raises:
            CurationConflictError: ``point_channel_changed`` if the point is now on another
                metric or in another unit, with the current ones.
            CurationValidationError: ``value_kind_change`` if the point holds no number.
        """
        point = self._load_points([cell])[0]
        if (point.measurement_type_id, point.unit) != (measurement_type_id, unit):
            raise CurationConflictError(
                "The point's metric or unit changed after it was read",
                "point_channel_changed",
                message=(
                    "The metric or unit of this measurement changed after it was loaded. "
                    "Review the measurement again before editing its value."
                ),
                measurement_type_id=str(point.measurement_type_id),
                unit=point.unit,
            )
        if point.value is None:
            raise CurationValidationError(
                "An edit cannot change the measurement's value kind", "value_kind_change"
            )
        return self._record_change(
            "edit_value",
            [point],
            [{**point.snapshot(), "value_numeric": value_numeric}],
            ctx=ctx,
            reason=reason,
        )

    def queue_remap(
        self,
        mapping: MetricMapping,
        *,
        ctx: AuditContext,
        reason: str,
        target: RemapTarget,
    ) -> IngestionJob:
        """Queue the single-attempt job that remaps one mapping and reprocesses its source."""
        RemapHandler(self._db, workspace_id=self._workspace_id).resolve_target(mapping, target)
        return enqueue_remap_metric_job(
            self._db,
            mapping=mapping,
            actor=ctx.actor_name,
            reason=reason,
            measurement_type_code=target.measurement_type_code,
            unit_id=target.unit_id,
            unit_symbol=target.unit_symbol,
            clear_unit=target.clear_unit,
            confirm_mapping=target.confirm_mapping,
            selection_query=target.selection_query,
            workspace_id=self._workspace_id,
        )

    def load_action(self, action_id: str | UUID, *, for_update: bool = False) -> CurationAction:
        """Return the workspace's curation action, or refuse it as not found."""
        query = self._db.query(CurationAction).filter(
            CurationAction.id == coerce_uuid(action_id),
            CurationAction.workspace_id == self._workspace_id,
        )
        if for_update:
            query = query.with_for_update().populate_existing()
        action = query.first()
        if action is None:
            raise CurationNotFoundError("CurationAction", str(action_id))
        self._adopt_workspace(action.workspace_id, target="CurationAction")
        return action

    def reverse_action(
        self,
        action_id: str | UUID,
        *,
        ctx: AuditContext,
        reason: str,
    ) -> CurationAction | IngestionJob:
        """Reverse a prior correction, or queue the single-attempt job that reverses a remap."""
        action = self.load_action(action_id, for_update=True)
        if action.action_type == "reverse_action":
            raise CurationConflictError("reverse_action records cannot be reversed")
        if action.status != "applied":
            raise CurationConflictError(f"CurationAction {action_id} is not applied")
        if action.action_type == "remap_metric":
            RemapHandler(self._db, workspace_id=self._workspace_id).reversal_target(action)
            return enqueue_reverse_remap_job(
                self._db,
                action=action,
                actor=ctx.actor_name,
                reason=reason,
                workspace_id=self._workspace_id,
            )

        restores_quality = sets_quality(action.action_type)
        restores_value = sets_value(action.action_type)
        points, snapshots = reversal_targets(
            self._db,
            action,
            restores_measurements=restores_quality or restores_value,
        )
        restored: list[MeasurementSnapshot] = []
        for point, snapshot in zip(points, snapshots, strict=True):
            after = point.snapshot()
            if restores_quality:
                after["quality"] = snapshot["quality"]
            if restores_value:
                after["value_numeric"] = snapshot.get("value_numeric")
            restored.append(after)
        reversal = self._record_change(
            "reverse_action",
            points,
            restored,
            ctx=ctx,
            reason=reason,
            reversed_action_id=action.id,
        )
        action.status = "reversed"
        action.reversed_by_action_id = reversal.id
        self._db.flush()
        return reversal

    def _apply_quality_action(
        self,
        action_type: str,
        cells: Iterable[SourceCell],
        *,
        quality: str,
        ctx: AuditContext,
        reason: str,
        selection_query: Mapping[str, JsonValue] | None,
    ) -> CurationAction:
        validate_quality_value(quality)
        points = self._load_points(cells)
        return self._record_change(
            action_type,
            points,
            [{**point.snapshot(), "quality": quality} for point in points],
            ctx=ctx,
            reason=reason,
            selection_query=selection_query,
        )

    def _record_change(
        self,
        action_type: str,
        points: list[CurationPoint],
        after: list[MeasurementSnapshot],
        *,
        ctx: AuditContext,
        reason: str,
        selection_query: Mapping[str, JsonValue] | None = None,
        reversed_action_id: UUID | None = None,
    ) -> CurationAction:
        """Journal the action that leaves each point in its after-state, and its overrides."""
        before = [point.snapshot() for point in points]
        before_state: MeasurementListState = {"measurements": before}
        after_state: MeasurementListState = {"measurements": after}
        changed_run_ids = sorted(
            {
                str(point.run_id)
                for point, previous, current in zip(points, before, after, strict=True)
                if previous != current
            }
        )
        with savepoint(self._db):
            action = record_curation_action(
                self._db,
                action_type=action_type,
                ctx=ctx,
                reason=reason,
                note=None,
                points=points,
                before_state=before_state,
                after_state=after_state,
                selection_query=selection_query,
                reversed_action_id=reversed_action_id,
                audit_metadata_extra={"changed_run_ids": changed_run_ids},
                workspace_id=self._workspace_id,
                log_event_fn=log_event,
            )
            write_point_overrides(self._db, action=action, snapshots=after)
            return action

    def load_mapping(self, mapping_id: str | UUID) -> MetricMapping:
        """Return the workspace's metric mapping, or refuse it as not found."""
        mapping = self._load_scoped_mapping(
            MetricMapping.id == coerce_uuid(mapping_id)
        )
        if mapping is None:
            raise CurationNotFoundError("MetricMapping", str(mapping_id))
        return mapping

    def load_column_mapping(
        self,
        data_source_id: str | UUID,
        column_name: str,
    ) -> MetricMapping:
        """Return the mapping of one column of the workspace's source, or refuse it."""
        mapping = self._load_scoped_mapping(
            MetricMapping.data_source_id == coerce_uuid(data_source_id),
            MetricMapping.column_name == column_name,
        )
        if mapping is None:
            raise CurationNotFoundError(
                "MetricMapping for data source",
                f"{data_source_id} column {column_name!r}",
            )
        return mapping

    def _load_points(self, cells: Iterable[SourceCell]) -> list[CurationPoint]:
        """Return the workspace's point at each cell, with its data source held."""
        targets = list(dict.fromkeys(cells))
        if not targets:
            raise CurationValidationError("at least one point is required")
        lock_cell_sources(self._db, self._workspace_id, targets)
        points = read_points(self._db, self._workspace_id, targets)
        if len(points) != len(targets):
            raise CurationNotFoundError("Measurement", "selection")
        return [points[cell] for cell in targets]

    def _load_scoped_mapping(self, *filters) -> MetricMapping | None:
        mapping = (
            self._db.query(MetricMapping)
            .join(DataSource, MetricMapping.data_source_id == DataSource.id)
            .filter(DataSource.workspace_id == self._workspace_id, *filters)
            .first()
        )
        if mapping is None:
            return None
        source = self._db.get(DataSource, mapping.data_source_id)
        if source is None:
            raise CurationNotFoundError("DataSource", str(mapping.data_source_id))
        self._adopt_workspace(source.workspace_id, target="DataSource")
        return mapping

    def _adopt_workspace(
        self,
        workspace_id: UUID | None,
        *,
        target: str,
    ) -> None:
        if workspace_id is None:
            raise CurationValidationError(f"{target} has no workspace owner")
        if self._workspace_id != workspace_id:
            raise CurationNotFoundError(target, "selection")
