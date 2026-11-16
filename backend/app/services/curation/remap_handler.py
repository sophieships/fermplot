"""Metric remap curation handler."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.clock import database_now
from app.models.domain import (
    AuditAction,
    CurationAction,
    DataSource,
    IngestionJob,
    MeasurementType,
    MetricMapping,
    TargetType,
    Unit,
    UnitResolutionState,
)
from app.services.audit import log_event, savepoint
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    ErrorSnapshot,
    JsonValue,
    MappingSnapshot,
    RemapAppliedAfterState,
    RemapBeforeState,
    RemapFailedAfterState,
    RequestedMapping,
    ReverseRemapAppliedAfterState,
    ReverseRemapBeforeState,
    ReverseRemapFailedAfterState,
    coerce_uuid,
    job_snapshot,
    mapping_counts,
    mapping_state,
    remap_audit_metadata,
    restore_mapping_state,
)
from app.services.curation.actions import record_curation_action
from app.services.curation_target_identity import column_target_identity
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.unit_resolution import load_unit_resolver

logger = logging.getLogger(__name__)

REPROCESS_FAILED_MESSAGE = safe_failure_message("remap_metric_reprocess_failed", {})


@dataclass(frozen=True)
class RemapTarget:
    """Target metric/unit identity for a mapping remap."""

    measurement_type_code: str
    unit_id: str | UUID | None = None
    unit_symbol: str | None = None
    clear_unit: bool = False
    confirm_mapping: bool = True
    selection_query: Mapping[str, JsonValue] | None = None


class RemapHandler:
    """Apply and reverse metric remap curation actions."""

    def __init__(
        self,
        db: Session,
        *,
        pipeline_cls: type[IngestionPipeline] = IngestionPipeline,
        log_event_fn=log_event,
        workspace_id: UUID | None = None,
    ):
        self._db = db
        self._pipeline_cls = pipeline_cls
        self._log_event = log_event_fn
        if workspace_id is None:
            raise CurationValidationError("Workspace context is required for remap")
        self._workspace_id = workspace_id

    def apply(
        self,
        mapping: MetricMapping,
        *,
        ctx: AuditContext,
        target: RemapTarget,
        reason: str,
        job: IngestionJob | None = None,
    ) -> CurationAction:
        """Apply a metric remap and reprocess the affected data source."""
        target_metric, target_unit = self.resolve_target(mapping, target)
        before_mapping = mapping_state(self._db, mapping)
        before_counts = mapping_counts(self._db, mapping)
        requested: RequestedMapping = {
            "measurement_type_code": target.measurement_type_code,
            "measurement_type_id": str(target_metric.id),
            "unit_id": str(target_unit.id) if target_unit is not None else None,
            "unit_symbol": target_unit.symbol if target_unit is not None else None,
            "clear_unit": target.clear_unit,
            "confirm_mapping": target.confirm_mapping,
        }
        try:
            with savepoint(self._db):
                self._apply_mapping_target(
                    mapping,
                    target_metric=target_metric,
                    target_unit=target_unit,
                    clear_unit=target.clear_unit,
                    confirm_mapping=target.confirm_mapping,
                )
                self._db.flush()
                job = self._reprocess(mapping, ctx=ctx, job=job)
                after_mapping = mapping_state(self._db, mapping)
                after_counts = mapping_counts(self._db, mapping)
                before_state: RemapBeforeState = {
                    "mapping": before_mapping,
                    "affected_counts": before_counts,
                }
                after_state: RemapAppliedAfterState = {
                    "mapping": after_mapping,
                    "requested_mapping": requested,
                    "affected_counts": after_counts,
                    "reprocess_job": job_snapshot(job),
                }
                return record_curation_action(
                    self._db,
                    action_type="remap_metric",
                    ctx=ctx,
                    reason=reason,
                    note=None,
                    measurements=[],
                    target_identity=column_target_identity(
                        data_source_id=mapping.data_source_id,
                        column_name=mapping.column_name,
                    ),
                    before_state=before_state,
                    after_state=after_state,
                    selection_query=target.selection_query,
                    audit_metadata_extra=remap_audit_metadata(
                        self._db,
                        mapping,
                        job_id=str(job.id),
                        job_status=job.status,
                        affected_counts=after_counts,
                    ),
                    workspace_id=self._workspace_id,
                    log_event_fn=self._log_event,
                )
        except Exception as exc:
            if job is None:
                self._db.rollback()
            restore_mapping_state(mapping, before_mapping)
            logger.exception("remap_metric reprocess failed for mapping %s", mapping.id)
            failed_job = self._record_failed_reprocess_job(
                mapping,
                ctx=ctx,
                job=job,
                current_step="remap_metric",
            )
            error: ErrorSnapshot = {
                "type": type(exc).__name__,
                "message": REPROCESS_FAILED_MESSAGE,
            }
            failed_before_state: RemapBeforeState = {
                "mapping": before_mapping,
                "affected_counts": before_counts,
            }
            failed_after_state: RemapFailedAfterState = {
                "mapping": before_mapping,
                "requested_mapping": requested,
                "reprocess_job": job_snapshot(failed_job),
                "error": error,
            }
            failed_action = record_curation_action(
                self._db,
                action_type="remap_metric",
                status="failed",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=[],
                target_identity=column_target_identity(
                    data_source_id=mapping.data_source_id,
                    column_name=mapping.column_name,
                ),
                before_state=failed_before_state,
                after_state=failed_after_state,
                selection_query=target.selection_query,
                audit_metadata_extra=remap_audit_metadata(
                    self._db,
                    mapping,
                    job_id=str(failed_job.id),
                    job_status=failed_job.status,
                    affected_counts=before_counts,
                ),
                workspace_id=self._workspace_id,
                log_event_fn=self._log_event,
            )
            raise RemapMetricError(
                REPROCESS_FAILED_MESSAGE,
                failed_action,
            ) from exc

    def resolve_target(
        self,
        mapping: MetricMapping,
        target: RemapTarget,
    ) -> tuple[MeasurementType, Unit | None]:
        """Return the active metric and unit a remap names, refusing one that cannot apply."""
        self._assert_mapping_workspace(mapping)
        self._validate_unit_selector(target)
        target_metric = self._load_metric_by_code(target.measurement_type_code)
        target_unit = self._resolve_unit(target.unit_id, target.unit_symbol)
        if not target.confirm_mapping and not mapping.is_confirmed:
            raise CurationValidationError("remap_metric requires a confirmed mapping for reprocess")
        return target_metric, target_unit

    def reversal_target(self, action: CurationAction) -> tuple[MappingSnapshot, MetricMapping]:
        """Return the mapping state an applied remap replaced and the mapping to restore it on."""
        if action.workspace_id != self._workspace_id:
            raise CurationNotFoundError("CurationAction", str(action.id))
        if action.status != "applied":
            raise CurationConflictError(f"CurationAction {action.id} is not applied")
        before_mapping = cast(
            MappingSnapshot | None,
            (action.before_state or {}).get("mapping"),
        )
        if not before_mapping:
            raise CurationValidationError(
                f"CurationAction {action.id} has no reversible mapping state"
            )
        return before_mapping, self._load_mapping(before_mapping["id"])

    def reverse(
        self,
        action: CurationAction,
        *,
        ctx: AuditContext,
        reason: str,
        job: IngestionJob | None = None,
    ) -> CurationAction:
        """Reverse a prior metric remap by replaying its recorded mapping state."""
        before_mapping, mapping = self.reversal_target(action)
        current_mapping = mapping_state(self._db, mapping)
        original_status = action.status
        original_reversed_by_action_id = action.reversed_by_action_id
        try:
            with savepoint(self._db):
                restore_mapping_state(mapping, before_mapping)
                action.status = "reversed"
                self._db.flush()
                job = self._reprocess(mapping, ctx=ctx, job=job)
                restored_mapping = mapping_state(self._db, mapping)
                after_counts = mapping_counts(self._db, mapping)
                before_state: ReverseRemapBeforeState = {"mapping": current_mapping}
                after_state: ReverseRemapAppliedAfterState = {
                    "mapping": restored_mapping,
                    "affected_counts": after_counts,
                    "reprocess_job": job_snapshot(job),
                }
                reversal = record_curation_action(
                    self._db,
                    action_type="reverse_action",
                    ctx=ctx,
                    reason=reason,
                    note=None,
                    measurements=[],
                    before_state=before_state,
                    after_state=after_state,
                    reversed_action_id=action.id,
                    audit_metadata_extra=remap_audit_metadata(
                        self._db,
                        mapping,
                        job_id=str(job.id),
                        job_status=job.status,
                        affected_counts=after_counts,
                    ),
                    workspace_id=self._workspace_id,
                    log_event_fn=self._log_event,
                )
                action.reversed_by_action_id = reversal.id
                self._db.flush()
                return reversal
        except Exception as exc:
            if job is None:
                self._db.rollback()
            restore_mapping_state(mapping, current_mapping)
            action.status = original_status
            action.reversed_by_action_id = original_reversed_by_action_id
            logger.exception("reverse remap_metric reprocess failed for mapping %s", mapping.id)
            failed_job = self._record_failed_reprocess_job(
                mapping,
                ctx=ctx,
                job=job,
                current_step="reverse_remap",
            )
            error: ErrorSnapshot = {
                "type": type(exc).__name__,
                "message": REPROCESS_FAILED_MESSAGE,
            }
            failed_before_state: ReverseRemapBeforeState = {"mapping": current_mapping}
            failed_after_state: ReverseRemapFailedAfterState = {
                "mapping": current_mapping,
                "target_mapping": before_mapping,
                "reprocess_job": job_snapshot(failed_job),
                "error": error,
            }
            failed_reversal = record_curation_action(
                self._db,
                action_type="reverse_action",
                status="failed",
                ctx=ctx,
                reason=reason,
                note=None,
                measurements=[],
                before_state=failed_before_state,
                after_state=failed_after_state,
                reversed_action_id=action.id,
                audit_metadata_extra=remap_audit_metadata(
                    self._db,
                    mapping,
                    job_id=str(failed_job.id),
                    job_status=failed_job.status,
                    affected_counts=mapping_counts(self._db, mapping),
                ),
                workspace_id=self._workspace_id,
                log_event_fn=self._log_event,
            )
            raise RemapMetricError(
                REPROCESS_FAILED_MESSAGE,
                failed_reversal,
            ) from exc

    def _load_mapping(self, mapping_id: str | UUID) -> MetricMapping:
        query = self._db.query(MetricMapping).join(
            DataSource,
            MetricMapping.data_source_id == DataSource.id,
        ).filter(DataSource.workspace_id == self._workspace_id)
        mapping = query.filter(
            MetricMapping.id == coerce_uuid(mapping_id)
        ).first()
        if mapping is None:
            raise CurationNotFoundError("MetricMapping", str(mapping_id))
        return mapping

    def _assert_mapping_workspace(self, mapping: MetricMapping) -> None:
        source = self._db.get(DataSource, mapping.data_source_id)
        if source is None or source.workspace_id != self._workspace_id:
            raise CurationNotFoundError("MetricMapping", str(mapping.id))

    def _reprocess(
        self,
        mapping: MetricMapping,
        *,
        ctx: AuditContext,
        job: IngestionJob | None,
    ) -> IngestionJob:
        kwargs = {
            "actor": ctx.actor_name,
            "ctx": ctx,
            "job": job,
        }
        if self._workspace_id is not None:
            kwargs["workspace_id"] = self._workspace_id
        return self._pipeline_cls(self._db).reprocess(
            str(mapping.data_source_id),
            **kwargs,
        )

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
            unit = self._db.get(Unit, coerce_uuid(unit_id))
            if unit is None:
                raise CurationNotFoundError("Unit", str(unit_id))
            return unit
        if unit_symbol is not None:
            unit = load_unit_resolver(self._db).resolve(unit_symbol).unit
            if unit is None:
                raise CurationNotFoundError("Unit", repr(unit_symbol))
            return unit
        return None

    def _validate_unit_selector(self, target: RemapTarget) -> None:
        unit_selectors = [
            target.unit_id is not None,
            target.unit_symbol is not None,
            target.clear_unit,
        ]
        if sum(unit_selectors) > 1:
            raise CurationValidationError("Use only one of unit_id, unit_symbol, or clear_unit")

    def _apply_mapping_target(
        self,
        mapping: MetricMapping,
        *,
        target_metric: MeasurementType,
        target_unit: Unit | None,
        clear_unit: bool,
        confirm_mapping: bool,
    ) -> None:
        mapping.measurement_type_id = target_metric.id
        # The state describes the mapping's current unit, so it moves with it; leaving it
        # behind would let a row claim a unit the mapping no longer carries.
        if clear_unit:
            mapping.unit_id = None
            mapping.unit_resolution = UnitResolutionState.ABSENT.value
        elif target_unit is not None:
            mapping.unit_id = target_unit.id
            mapping.unit_resolution = UnitResolutionState.RESOLVED.value
        mapping.resolution_method = "manual"
        mapping.ignore_reason = None
        mapping.confidence = 100.0
        mapping.candidates_json = []
        if confirm_mapping:
            mapping.is_confirmed = True
        if not mapping.is_confirmed:
            raise CurationValidationError("remap_metric requires a confirmed mapping for reprocess")

    def _record_failed_reprocess_job(
        self,
        mapping: MetricMapping,
        *,
        ctx: AuditContext,
        job: IngestionJob | None = None,
        current_step: str = "remap_metric",
    ) -> IngestionJob:
        now = database_now(self._db)
        if job is None:
            job = IngestionJob(
                data_source_id=mapping.data_source_id,
                started_at=now,
                actor=ctx.actor_name,
            )
            self._db.add(job)
        job.status = "failed"
        job.current_step = current_step
        job.error_message = REPROCESS_FAILED_MESSAGE
        job.error_detail = {
            "code": "remap_metric_reprocess_failed",
            "mapping_id": str(mapping.id),
            "data_source_id": str(mapping.data_source_id),
            "column_name": mapping.column_name,
        }
        job.completed_at = now
        job.actor = ctx.actor_name
        self._db.flush()
        self._log_event(
            self._db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type=TargetType.INGESTION_JOB,
            target_id=str(job.id),
            after=job_snapshot(job),
            workspace_id=self._workspace_id,
        )
        return job
