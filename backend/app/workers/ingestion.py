"""Single-process ingestion worker backed by IngestionJob rows."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.auth import workspace_enforcement_enabled
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import CurationAction, DataSource, IngestionJob, MetricMapping
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import worker_failure_snapshot
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
)
from app.services.ingestion_pipeline import IngestionPipeline

logger = logging.getLogger(__name__)

WorkerJobKind = Literal["ingest", "reprocess", "remap_metric", "reverse_remap", "assay"]


@dataclass(frozen=True)
class WorkerJobPayload:
    """Serializable worker payload embedded in IngestionJob.step_details."""

    kind: WorkerJobKind
    file_path: str | None = None
    run_id: str | None = None
    timezone: str | None = None
    mapping_id: str | None = None
    action_id: str | None = None
    reason: str | None = None
    measurement_type_code: str | None = None
    unit_id: str | None = None
    unit_symbol: str | None = None
    clear_unit: bool | None = None
    confirm_mapping: bool | None = None
    selection_query: Mapping[str, object] | None = None
    workspace_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        """Serialize payload fields for JSON storage."""
        return {
            "kind": self.kind,
            "file_path": self.file_path,
            "run_id": self.run_id,
            "timezone": self.timezone,
            "mapping_id": self.mapping_id,
            "action_id": self.action_id,
            "reason": self.reason,
            "measurement_type_code": self.measurement_type_code,
            "unit_id": self.unit_id,
            "unit_symbol": self.unit_symbol,
            "clear_unit": self.clear_unit,
            "confirm_mapping": self.confirm_mapping,
            "selection_query": dict(self.selection_query or {}),
            "workspace_id": self.workspace_id,
        }


def _worker_payload(job: IngestionJob) -> WorkerJobPayload:
    details = job.step_details or {}
    raw_payload = details.get("worker") if isinstance(details, dict) else None
    if not isinstance(raw_payload, dict):
        raise CurationValidationError(f"Ingestion job {job.id} has no worker payload")
    kind = raw_payload.get("kind")
    if kind not in {"ingest", "reprocess", "remap_metric", "reverse_remap", "assay"}:
        raise CurationValidationError(
            f"Ingestion job {job.id} has unsupported worker kind {kind!r}"
        )
    return WorkerJobPayload(
        kind=kind,
        file_path=raw_payload.get("file_path"),
        run_id=raw_payload.get("run_id"),
        timezone=raw_payload.get("timezone"),
        mapping_id=raw_payload.get("mapping_id"),
        action_id=raw_payload.get("action_id"),
        reason=raw_payload.get("reason"),
        measurement_type_code=raw_payload.get("measurement_type_code"),
        unit_id=raw_payload.get("unit_id"),
        unit_symbol=raw_payload.get("unit_symbol"),
        clear_unit=raw_payload.get("clear_unit"),
        confirm_mapping=raw_payload.get("confirm_mapping"),
        selection_query=raw_payload.get("selection_query"),
        workspace_id=raw_payload.get("workspace_id"),
    )


def _set_worker_payload(job: IngestionJob, payload: WorkerJobPayload) -> None:
    details = dict(job.step_details or {})
    details["worker"] = payload.as_dict()
    job.step_details = details


def _job_workspace_id(
    db: Session,
    data_source_id: str | UUID,
    requested_workspace_id: str | UUID | None,
) -> str | None:
    """Snapshot and validate the source workspace for queued work."""
    get = getattr(db, "get", None)
    data_source = get(DataSource, data_source_id) if callable(get) else None
    if (
        not workspace_enforcement_enabled()
        and (data_source is None or data_source.workspace_id is None)
    ):
        return str(requested_workspace_id or LEGACY_QUARANTINE_ID)
    if data_source is None or data_source.workspace_id is None:
        raise CurationValidationError(
            f"DataSource {data_source_id} has no workspace owner"
        )
    if (
        requested_workspace_id is not None
        and UUID(str(requested_workspace_id)) != data_source.workspace_id
    ):
        raise CurationValidationError(
            f"DataSource {data_source_id} does not belong to the requested workspace"
        )
    return str(data_source.workspace_id)


def enqueue_ingestion_job(
    db: Session,
    *,
    file_path: str,
    data_source_id: str,
    run_id: str,
    timezone_name: str,
    actor: str,
    workspace_id: str | UUID | None = None,
) -> IngestionJob:
    """Create a pending ingestion job for worker execution."""
    job = IngestionJob(
        data_source_id=data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
    )
    _set_worker_payload(
        job,
        WorkerJobPayload(
            kind="ingest",
            file_path=file_path,
            run_id=run_id,
            timezone=timezone_name,
            workspace_id=_job_workspace_id(db, data_source_id, workspace_id),
        ),
    )
    db.add(job)
    db.flush()
    return job


def enqueue_assay_ingestion_job(
    db: Session,
    *,
    file_path: str,
    data_source_id: str,
    run_id: str,
    timezone_name: str,
    actor: str,
    workspace_id: str | UUID | None = None,
) -> IngestionJob:
    """Create a pending assay-ingestion job for worker execution."""
    job = IngestionJob(
        data_source_id=data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
    )
    _set_worker_payload(
        job,
        WorkerJobPayload(
            kind="assay",
            file_path=file_path,
            run_id=run_id,
            timezone=timezone_name,
            workspace_id=_job_workspace_id(db, data_source_id, workspace_id),
        ),
    )
    db.add(job)
    db.flush()
    return job


def enqueue_reprocess_job(
    db: Session,
    *,
    data_source_id: str,
    actor: str,
    workspace_id: str | UUID | None = None,
) -> IngestionJob:
    """Create a pending reprocess job for worker execution."""
    job = IngestionJob(
        data_source_id=data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
    )
    _set_worker_payload(
        job,
        WorkerJobPayload(
            kind="reprocess",
            workspace_id=_job_workspace_id(db, data_source_id, workspace_id),
        ),
    )
    db.add(job)
    db.flush()
    return job


def enqueue_remap_metric_job(
    db: Session,
    *,
    mapping: MetricMapping,
    actor: str,
    reason: str,
    measurement_type_code: str,
    unit_id: str | UUID | None = None,
    unit_symbol: str | None = None,
    clear_unit: bool = False,
    confirm_mapping: bool = True,
    selection_query: Mapping[str, object] | None = None,
    workspace_id: str | UUID | None = None,
) -> IngestionJob:
    """Create a pending metric-remap job for worker execution."""
    job = IngestionJob(
        data_source_id=mapping.data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
    )
    _set_worker_payload(
        job,
        WorkerJobPayload(
            kind="remap_metric",
            mapping_id=str(mapping.id),
            reason=reason,
            measurement_type_code=measurement_type_code,
            unit_id=str(unit_id) if unit_id is not None else None,
            unit_symbol=unit_symbol,
            clear_unit=clear_unit,
            confirm_mapping=confirm_mapping,
            selection_query=selection_query,
            workspace_id=_job_workspace_id(
                db,
                mapping.data_source_id,
                workspace_id,
            ),
        ),
    )
    db.add(job)
    db.flush()
    return job


def enqueue_reverse_remap_job(
    db: Session,
    *,
    action: CurationAction,
    actor: str,
    reason: str,
    workspace_id: str | UUID | None = None,
) -> IngestionJob:
    """Create a pending remap reversal job for worker execution."""
    data_source_id = (action.audit_target_metadata or {}).get("data_source_id")
    if not data_source_id:
        raise CurationValidationError(f"CurationAction {action.id} does not include data_source_id")
    job = IngestionJob(
        data_source_id=data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
    )
    _set_worker_payload(
        job,
        WorkerJobPayload(
            kind="reverse_remap",
            action_id=str(action.id),
            reason=reason,
            workspace_id=_job_workspace_id(
                db,
                data_source_id,
                workspace_id or action.workspace_id,
            ),
        ),
    )
    db.add(job)
    db.flush()
    return job


class IngestionWorker:
    """Claim and execute queued ingestion jobs in-process."""

    def __init__(
        self,
        db: Session,
        *,
        pipeline_cls: type[IngestionPipeline] = IngestionPipeline,
    ):
        self._db = db
        self._pipeline_cls = pipeline_cls

    def claim_next(self) -> IngestionJob | None:
        """Claim the oldest pending job using SKIP LOCKED where supported."""
        query = (
            self._db.query(IngestionJob)
            .filter(IngestionJob.status == "pending")
            .order_by(IngestionJob.created_at.asc(), IngestionJob.id.asc())
        )
        if hasattr(query, "with_for_update"):
            query = query.with_for_update(skip_locked=True)
        job = query.first()
        if job is None:
            return None
        self._record_claim(job)
        return job

    def _record_claim(self, job: IngestionJob) -> None:
        """Record a worker claim/attempt before executing a pending job."""
        job.job_attempt = (job.job_attempt or 0) + 1
        job.current_step = "claimed"
        job.last_error_at = None
        job.last_error_type = None
        job.last_error_message = None
        self._db.flush()

    def run_once(
        self,
        *,
        actor: str | None = None,
        ctx: AuditContext | None = None,
    ) -> IngestionJob | CurationAction | None:
        """Claim and execute one pending job, returning the job if one existed."""
        job = self.claim_next()
        if job is None:
            return None
        return self.run_job(job, actor=actor, ctx=ctx)

    def run_job(
        self,
        job: IngestionJob,
        *,
        actor: str | None = None,
        ctx: AuditContext | None = None,
        persist_failure: bool = False,
    ) -> IngestionJob | CurationAction:
        """Execute a claimed job through the ingestion pipeline."""
        if job.status == "completed":
            return job
        if job.status == "running":
            raise CurationConflictError(f"Ingestion job {job.id} is already running")
        if job.status not in {"pending", "failed"}:
            raise CurationValidationError(
                f"Ingestion job {job.id} cannot run from status {job.status!r}"
            )
        if job.status == "failed" or job.current_step != "claimed":
            self._record_claim(job)
        attempt = job.job_attempt or 0
        worker_actor = actor or job.actor or "ingestion-worker"
        pipeline_actor = job.actor or worker_actor
        try:
            payload = _worker_payload(job)
            self._validate_job_workspace(job, payload)
            ctx = ctx or AuditContext.from_worker(worker_actor, job_id=job.id)
            pipeline = self._pipeline_cls(self._db)
            if payload.kind == "ingest":
                if not payload.file_path or not payload.run_id or not payload.timezone:
                    raise CurationValidationError(
                        f"Ingestion job {job.id} has incomplete ingest payload"
                    )
                pipeline.run(
                    file_path=payload.file_path,
                    data_source_id=str(job.data_source_id),
                    run_id=payload.run_id,
                    timezone=payload.timezone,
                    actor=pipeline_actor,
                    ctx=ctx,
                    job=job,
                    workspace_id=payload.workspace_id,
                )
            elif payload.kind == "assay":
                if not payload.file_path or not payload.run_id or not payload.timezone:
                    raise CurationValidationError(
                        f"Ingestion job {job.id} has incomplete assay payload"
                    )
                pipeline.run_assay(
                    file_path=payload.file_path,
                    data_source_id=str(job.data_source_id),
                    run_id=payload.run_id,
                    timezone=payload.timezone,
                    actor=pipeline_actor,
                    ctx=ctx,
                    job=job,
                    workspace_id=payload.workspace_id,
                )
            elif payload.kind == "reprocess":
                pipeline.reprocess(
                    data_source_id=str(job.data_source_id),
                    actor=pipeline_actor,
                    ctx=ctx,
                    job=job,
                    workspace_id=payload.workspace_id,
                )
            elif payload.kind == "remap_metric":
                return self._run_remap_metric(job, payload, ctx)
            elif payload.kind == "reverse_remap":
                return self._run_reverse_remap(job, payload, ctx)
            else:
                raise CurationValidationError(f"Unsupported ingestion job kind {payload.kind!r}")
        except Exception as exc:
            if persist_failure:
                self._record_persistent_failure(job, exc, attempt=attempt)
            else:
                self._record_failure(job, exc)
            raise
        return job

    def _validate_job_workspace(
        self,
        job: IngestionJob,
        payload: WorkerJobPayload,
    ) -> None:
        """Reject jobs whose immutable workspace snapshot drifted from the source."""
        if not workspace_enforcement_enabled():
            return
        if payload.workspace_id is None:
            raise CurationValidationError(
                f"Ingestion job {job.id} has no workspace snapshot"
            )
        source = self._db.get(DataSource, job.data_source_id)
        if source is None or source.workspace_id is None:
            raise CurationValidationError(
                f"Ingestion job {job.id} source has no workspace owner"
            )
        try:
            payload_workspace_id = UUID(payload.workspace_id)
        except (TypeError, ValueError) as exc:
            raise CurationValidationError(
                f"Ingestion job {job.id} has an invalid workspace snapshot"
            ) from exc
        if source.workspace_id != payload_workspace_id:
            raise CurationValidationError(
                f"Ingestion job {job.id} workspace snapshot does not match its source"
            )

    def _run_remap_metric(
        self,
        job: IngestionJob,
        payload: WorkerJobPayload,
        ctx: AuditContext,
    ) -> CurationAction:
        if not payload.mapping_id or not payload.reason or not payload.measurement_type_code:
            raise CurationValidationError(f"Ingestion job {job.id} has incomplete remap payload")
        mapping = self._db.get(MetricMapping, UUID(payload.mapping_id))
        if mapping is None:
            raise CurationNotFoundError("MetricMapping", payload.mapping_id)
        workspace_id = UUID(payload.workspace_id) if payload.workspace_id is not None else None
        target = RemapTarget(
            measurement_type_code=payload.measurement_type_code,
            unit_id=payload.unit_id,
            unit_symbol=payload.unit_symbol,
            clear_unit=bool(payload.clear_unit),
            confirm_mapping=payload.confirm_mapping is not False,
            selection_query=payload.selection_query or {"metric_mapping_id": str(mapping.id)},
        )
        action = RemapHandler(
            self._db,
            pipeline_cls=self._pipeline_cls,
            workspace_id=workspace_id,
        ).apply(
            mapping,
            ctx=ctx,
            target=target,
            reason=payload.reason,
            job=job,
        )
        self._store_curation_action_id(job, action)
        return action

    def _run_reverse_remap(
        self,
        job: IngestionJob,
        payload: WorkerJobPayload,
        ctx: AuditContext,
    ) -> CurationAction:
        if not payload.action_id or not payload.reason:
            raise CurationValidationError(
                f"Ingestion job {job.id} has incomplete reverse-remap payload"
            )
        action = self._db.get(CurationAction, UUID(payload.action_id))
        if action is None:
            raise CurationNotFoundError("CurationAction", payload.action_id)
        workspace_id = UUID(payload.workspace_id) if payload.workspace_id is not None else None
        reversal = RemapHandler(
            self._db,
            pipeline_cls=self._pipeline_cls,
            workspace_id=workspace_id,
        ).reverse(
            action,
            ctx=ctx,
            reason=payload.reason,
            job=job,
        )
        self._store_curation_action_id(job, reversal)
        return reversal

    def _store_curation_action_id(
        self,
        job: IngestionJob,
        action: CurationAction,
    ) -> None:
        details = dict(job.step_details or {})
        worker = dict(details.get("worker") or {})
        worker["curation_action_id"] = str(action.id)
        details["worker"] = worker
        job.step_details = details
        self._db.flush()

    def _record_failure(self, job: IngestionJob, exc: Exception) -> None:
        now = datetime.now(timezone.utc)
        existing_detail = job.error_detail if isinstance(job.error_detail, dict) else None
        failure_detail = worker_failure_snapshot(job, exc)
        job.status = "failed"
        job.last_error_at = now
        job.last_error_type = type(exc).__name__
        job.last_error_message = str(exc)
        job.error_message = str(exc)
        if existing_detail:
            job.error_detail = {**existing_detail, "worker_failure": failure_detail}
        else:
            job.error_detail = failure_detail
        job.completed_at = now
        self._db.flush()

    def _record_persistent_failure(
        self,
        job: IngestionJob,
        exc: Exception,
        *,
        attempt: int,
    ) -> None:
        job_id = job.id
        self._db.rollback()
        persistent_job = self._db.get(IngestionJob, job_id)
        if persistent_job is None:
            logger.error(
                "Cannot persist failure for ingestion job %s after rollback; row missing",
                job_id,
            )
            return
        persistent_job.job_attempt = attempt
        self._record_failure(persistent_job, exc)
        self._db.commit()
