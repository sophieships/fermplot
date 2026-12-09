"""Ingestion as a kind on the shared job loop: its queue entry, its claim hooks and one attempt."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, exists, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import set_committed_value

from app.core.attempt_policies import (
    FAILURE_POLICIES,
    FAMILY_POLICIES,
    LEASE_EXPIRED_CODE,
    UNCLASSIFIED_FAILURE_CODE,
    policy_for,
)
from app.core.authorization import active_workspace
from app.core.clock import database_now
from app.core.env import env_int
from app.core.ingestion_status import (
    INGESTION_FAILED,
    INGESTION_JOB,
    IngestionActor,
    IngestionJobStatus,
)
from app.core.job_status import JobRefusal, JobState
from app.core.release import running_release
from app.core.state_machine import transition
from app.models.domain import (
    AuditAction,
    CommandReceipt,
    CurationAction,
    DataSource,
    IngestionJob,
    Job,
    MetricMapping,
    Run,
    TargetType,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.bioprocess import ResolutionStatus
from app.services.attempt_lease import (
    AttemptLease,
    AttemptProgress,
    LeaseLostError,
    fenced_job_move,
    holds_lease,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import JsonValue
from app.services.command_receipts import CommandContext
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from app.services.curation_errors import (
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.services.ingestion_artifacts import reopen_failed_upload
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.ingestion_pipeline import CodedIngestionInputError, IngestionPipeline
from app.services.initiating_authority import initiating_workspace_is_authorized
from app.services.jobs import NewJob, enqueue, enqueue_unreceipted
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.unit_resolution import UNIT_NOTICE_REASONS
from app.workers import job_queue
from app.workers.engine import create_worker_engine
from app.workers.failure_envelope import FailureEnvelope, capture_failure_envelope
from app.workers.ingestion_payload import (
    WorkerJobPayload,
    WorkerPayloadError,
    set_worker_payload,
    worker_payload,
)
from app.workers.ingestion_result import complete_ingestion_artifacts
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_loop import KindLoop
from app.workers.job_queue import JobClaim, JobRefused
from app.workers.job_wake import wake_on_commit

logger = logging.getLogger(__name__)

# One sentence per reason a normalized row was left uncurated, keyed by the `reason` the
# normalize step records (`UNIT_NOTICE_REASONS`).
_UNIT_NOTICE_SENTENCES = {
    "unresolved": "their unit symbol matched no unit",
    "incompatible": "their unit is not on the metric's dimension",
}
# A reason with no sentence here is counted on the run data and silently absent from the
# job warnings, so a third one must fail at import rather than at the reader.
assert set(_UNIT_NOTICE_SENTENCES) == set(UNIT_NOTICE_REASONS.values())

INGESTION_JOB_KIND = "ingestion"
_POLICY = FAMILY_POLICIES["ingestion"]

# The attempt writes all of these from its detached generation, so a column left out
# here is one an attempt can never change.
_ATTEMPT_COLUMNS = (
    "current_step",
    "step_details",
    "error_message",
    "error_detail",
    "started_at",
    "completed_at",
    "failure_kind",
    "last_error_at",
    "last_error_type",
    "last_error_message",
    "actor",
)

SINGLE_ATTEMPT_KINDS = frozenset({"remap_metric", "reverse_remap"})
REMAP_FAILED_CODE = "remap_metric_reprocess_failed"

QueuedBy = CommandContext | Principal
"""Who queues a generation: a command, whose receipt the job names, or a principal."""


class AttemptRollbackError(RuntimeError):
    """Raised when the worker session's rollback fails; the worker process must end."""


def single_attempt_job(job: IngestionJob) -> bool:
    """Return whether the job is a remap or its reversal, which runs once and is never retried."""
    worker = (job.step_details or {}).get("worker")
    return isinstance(worker, dict) and worker.get("kind") in SINGLE_ATTEMPT_KINDS


def _queued_workspace(queued_by: QueuedBy) -> UUID:
    if isinstance(queued_by, CommandContext):
        return queued_by.workspace_id
    return active_workspace(queued_by).id


def _stage_job(db: Session, queued_by: QueuedBy, job: IngestionJob, max_attempts: int) -> None:
    """Stage the queue entry of a flushed generation on the caller's transaction."""
    entry = NewJob(kind=INGESTION_JOB_KIND, max_attempts=max_attempts, id=job.id)
    if isinstance(queued_by, CommandContext):
        enqueue(db, queued_by, entry)
    else:
        enqueue_unreceipted(db, queued_by, entry)
    wake_on_commit(db, INGESTION_JOB_KIND)


def _queue(
    db: Session,
    queued_by: QueuedBy,
    *,
    data_source_id: str | UUID,
    actor: str,
    payload: WorkerJobPayload,
    max_attempts: int = _POLICY.max_attempts,
) -> IngestionJob:
    """Flush a pending generation and stage its job; nothing is committed."""
    job = IngestionJob(
        id=uuid4(),
        data_source_id=data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
    )
    set_worker_payload(job, payload)
    db.add(job)
    db.flush()
    _stage_job(db, queued_by, job, max_attempts)
    return job


def _job_workspace_id(db: Session, data_source_id: str | UUID, queued_by: QueuedBy) -> str:
    """Snapshot the source's workspace, refusing a source outside the queuing workspace."""
    data_source = db.get(DataSource, data_source_id)
    if data_source is None or data_source.workspace_id is None:
        raise CurationValidationError(f"DataSource {data_source_id} has no workspace owner")
    if _queued_workspace(queued_by) != data_source.workspace_id:
        raise CurationValidationError(
            f"DataSource {data_source_id} does not belong to the requested workspace"
        )
    return str(data_source.workspace_id)


def enqueue_ingestion_job(
    db: Session,
    queued_by: QueuedBy,
    *,
    file_path: str,
    data_source_id: str,
    run_id: str,
    timezone_name: str | None,
    actor: str,
    destination_intent_id: UUID | None = None,
) -> IngestionJob:
    """Queue a generation that ingests one stored file."""
    return _queue(
        db,
        queued_by,
        data_source_id=data_source_id,
        actor=actor,
        payload=WorkerJobPayload(
            kind="ingest",
            file_path=file_path,
            run_id=run_id,
            timezone=timezone_name,
            workspace_id=_job_workspace_id(db, data_source_id, queued_by),
            destination_intent_id=str(destination_intent_id) if destination_intent_id else None,
        ),
    )


def enqueue_assay_ingestion_job(
    db: Session,
    queued_by: QueuedBy,
    *,
    file_path: str,
    data_source_id: str,
    run_id: str,
    timezone_name: str | None,
    actor: str,
    destination_intent_id: UUID | None = None,
) -> IngestionJob:
    """Queue a generation that ingests one stored assay file."""
    return _queue(
        db,
        queued_by,
        data_source_id=data_source_id,
        actor=actor,
        payload=WorkerJobPayload(
            kind="assay",
            file_path=file_path,
            run_id=run_id,
            timezone=timezone_name,
            workspace_id=_job_workspace_id(db, data_source_id, queued_by),
            destination_intent_id=str(destination_intent_id) if destination_intent_id else None,
        ),
    )


def enqueue_reprocess_job(
    db: Session,
    queued_by: QueuedBy,
    *,
    data_source_id: str,
    actor: str,
) -> IngestionJob:
    """Queue a generation that reprocesses one source from its stored file."""
    return _queue(
        db,
        queued_by,
        data_source_id=data_source_id,
        actor=actor,
        payload=WorkerJobPayload(
            kind="reprocess",
            workspace_id=_job_workspace_id(db, data_source_id, queued_by),
        ),
    )


def enqueue_audited_reprocess_job(
    db: Session, context: CommandContext, source: DataSource
) -> IngestionJob:
    """Create a pending reprocess job for a command and stage its audit row."""
    job = enqueue_reprocess_job(
        db,
        context,
        data_source_id=str(source.id),
        actor=context.actor.display_name or str(context.actor.id),
    )
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.INGESTION_JOB,
        target_id=str(job.id),
        after={"data_source_id": str(source.id), "kind": "reprocess", "status": job.status},
        workspace_id=context.workspace_id,
        strict=True,
    )
    return job


def enqueue_remap_metric_job(
    db: Session,
    queued_by: QueuedBy,
    *,
    mapping: MetricMapping,
    actor: str,
    reason: str,
    measurement_type_code: str,
    unit_id: str | UUID | None = None,
    unit_symbol: str | None = None,
    clear_unit: bool = False,
    confirm_mapping: bool = True,
    selection_query: Mapping[str, JsonValue] | None = None,
) -> IngestionJob:
    """Queue the single-attempt generation that remaps one mapping and reprocesses its source."""
    return _queue(
        db,
        queued_by,
        data_source_id=mapping.data_source_id,
        actor=actor,
        max_attempts=1,
        payload=WorkerJobPayload(
            kind="remap_metric",
            mapping_id=str(mapping.id),
            reason=reason,
            measurement_type_code=measurement_type_code,
            unit_id=str(unit_id) if unit_id is not None else None,
            unit_symbol=unit_symbol,
            clear_unit=clear_unit,
            confirm_mapping=confirm_mapping,
            selection_query=selection_query,
            workspace_id=_job_workspace_id(db, mapping.data_source_id, queued_by),
        ),
    )


def enqueue_reverse_remap_job(
    db: Session,
    queued_by: QueuedBy,
    *,
    action: CurationAction,
    actor: str,
    reason: str,
) -> IngestionJob:
    """Queue the single-attempt generation that reverses one applied remap."""
    data_source_id = (action.audit_target_metadata or {}).get("data_source_id")
    if not data_source_id:
        raise CurationValidationError(f"CurationAction {action.id} does not include data_source_id")
    return _queue(
        db,
        queued_by,
        data_source_id=data_source_id,
        actor=actor,
        max_attempts=1,
        payload=WorkerJobPayload(
            kind="reverse_remap",
            action_id=str(action.id),
            reason=reason,
            workspace_id=_job_workspace_id(db, data_source_id, queued_by),
        ),
    )


def operator_retry(db: Session, job_id: UUID, queued_by: QueuedBy) -> IngestionJob:
    """Stage an operator's retry of one terminal generation under a fresh job of its id.

    The ended job goes: a terminal job never runs again, and the generation's history
    stays on the generation.
    """
    job = db.get(IngestionJob, job_id)
    if job is None:
        raise CurationNotFoundError("IngestionJob", str(job_id))
    if not INGESTION_FAILED.holds(job.status):
        raise CurationConflictError(
            f"Ingestion job {job.id} is not in a terminal failure state",
            "ingestion_job_not_failed",
        )
    if single_attempt_job(job) or (job.error_detail or {}).get("code") == REMAP_FAILED_CODE:
        raise CurationConflictError("Remap jobs cannot be retried", "remap_job_not_retryable")
    db.execute(delete(Job).where(Job.id == job.id, Job.kind == INGESTION_JOB_KIND))
    job.status = IngestionJobStatus.PENDING
    job.current_step = "operator_retry"
    job.failure_kind = None
    job.error_message = None
    job.error_detail = None
    job.completed_at = None
    details = dict(job.step_details or {})
    if isinstance(details.get("worker"), dict):
        details["worker"] = {**details["worker"], "operator_retry": True}
        job.step_details = details
    reopen_failed_upload(db, job)
    db.flush()
    _stage_job(db, queued_by, job, _POLICY.max_attempts)
    return job


def processed_row_count(step_details: Mapping[str, object] | None) -> int | None:
    """Return the rows a generation processed, or None before its last scientific step."""
    details = step_details or {}
    assay, parse, curate = (
        step if isinstance(step := details.get(name), dict) else None
        for name in ("assay_ingest", "parse", "curate")
    )
    if assay is None and curate is None:
        return None
    return int(
        (assay or {}).get("rows_parsed")
        or (parse or {}).get("total_rows")
        or (curate or {}).get("rows_curated")
        or 0
    )


def _step(details: Mapping[str, object], name: str) -> dict[str, Any]:
    """Return one pipeline step's recorded details, or an empty mapping when it has none."""
    step = details.get(name)
    return step if isinstance(step, dict) else {}


class IngestionWorker:
    """Run claims of ingestion jobs on one session."""

    def __init__(
        self,
        db: Session,
        *,
        pipeline_cls: type[IngestionPipeline] = IngestionPipeline,
        worker_id: str | None = None,
        heartbeat_session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self._db = db
        self._pipeline_cls = pipeline_cls
        self._worker_id = worker_id or f"ingestion-worker:{uuid4()}"
        self._heartbeat_session_factory = heartbeat_session_factory
        if self._heartbeat_session_factory is None:
            bind = db.get_bind()
            # An Engine only: a factory derived from a Connection would share this
            # session's transaction, so a progress commit would end the scientific
            # one mid-attempt.
            if isinstance(bind, Engine):
                self._heartbeat_session_factory = sessionmaker(bind=bind)
        if self._heartbeat_session_factory is None:
            logger.warning(
                "Ingestion worker %s has no separate session; it cannot commit progress "
                "while an attempt runs",
                self._worker_id,
            )

    def run_once(
        self,
        *,
        actor: str | None = None,
        ctx: AuditContext | None = None,
    ) -> IngestionJob | CurationAction | None:
        """Claim and run one due ingestion job on this session, for tests.

        Nothing renews the claim, so an attempt that outlasts the lease is refused
        publication; the worker process and its scripts run claims through
        ``ingestion_loop``, whose watch renews them. The returned job is detached from
        this session and carries the state the attempt published.

        Raises:
            LeaseLostError: When the claim was lost before this attempt could write
                its result, so nothing this attempt produced is committed.
        """
        claim = job_queue.claim(self._db, INGESTION_KIND, owner=self._worker_id)
        if claim is None:
            self._rollback()
            return None
        self._commit()
        return self.run_claim(claim, actor=actor, ctx=ctx)

    def run_claim(
        self,
        claim: JobClaim,
        *,
        actor: str | None = None,
        ctx: AuditContext | None = None,
    ) -> IngestionJob | CurationAction:
        """Run one claimed generation, then publish it or release its job.

        Raises:
            LeaseLostError: When the claim was lost or refused before this attempt
                could write its result.
            Exception: The attempt's own failure, after its job was released.
        """
        lease = AttemptLease(job_id=claim.job_id, token=claim.token)
        job = self._db.get(IngestionJob, claim.job_id, populate_existing=True)
        if job is None or job.status != IngestionJobStatus.PENDING:
            self._rollback()
            raise LeaseLostError(f"Ingestion job {claim.job_id} has no pending generation")
        # Detached: the pipeline's step writes then stay in memory, so the only
        # generation lock the scientific transaction takes is FOR KEY SHARE, which a
        # progress write's plain UPDATE does not conflict with (#639).
        self._db.expunge(job)
        # The pipeline moves the generation it runs out of `running`. The stored row
        # stays `pending` until publication, so only this copy reads `running`.
        set_committed_value(job, "status", IngestionJobStatus.RUNNING)
        attempt = claim.attempt
        worker_actor = actor or job.actor or "ingestion-worker"
        pipeline_actor = job.actor or worker_actor
        result: IngestionJob | CurationAction = job
        prepared_destination = None
        bound_destination = None
        try:
            payload = worker_payload(job)
            if payload.destination_intent_id is not None:
                from app.services.upload_destination import prepare_upload_destination

                prepared_destination = prepare_upload_destination(
                    self._db,
                    job=job,
                    intent_id=UUID(payload.destination_intent_id),
                    run_id=UUID(payload.run_id),
                )
            self._hold(lease)
            if prepared_destination is not None:
                from app.services.upload_destination import stage_upload_destination

                bound_destination = stage_upload_destination(self._db, prepared_destination)
                pipeline_actor = prepared_destination.context.actor.display_name
                ctx = prepared_destination.context.audit
            self._validate_job_workspace(job, payload)
            # A remap's curation action records its requester, not the worker (#1340).
            ctx = ctx or AuditContext.from_worker(
                pipeline_actor if payload.kind in SINGLE_ATTEMPT_KINDS else worker_actor,
                job_id=job.id,
            )
            pipeline = self._pipeline_cls(
                self._db,
                progress=(
                    AttemptProgress(self._heartbeat_session_factory, lease)
                    if self._heartbeat_session_factory is not None
                    else None
                ),
            )
            if payload.kind in {"ingest", "assay"} and self._replaces_completed(job, payload):
                pipeline.reprocess(
                    data_source_id=str(job.data_source_id),
                    actor=pipeline_actor,
                    ctx=ctx,
                    job=job,
                    workspace_id=payload.workspace_id,
                )
            elif payload.kind == "ingest":
                if payload.file_path in (None, "") or payload.run_id in (None, ""):
                    raise WorkerPayloadError(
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
                if payload.file_path in (None, "") or payload.run_id in (None, ""):
                    raise WorkerPayloadError(f"Ingestion job {job.id} has incomplete assay payload")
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
                result = self._run_remap_metric(job, payload, ctx)
            elif payload.kind == "reverse_remap":
                result = self._run_reverse_remap(job, payload, ctx)
            else:
                raise WorkerPayloadError(f"Unsupported ingestion job kind {payload.kind!r}")
            if prepared_destination is not None and bound_destination is not None:
                from app.services.upload_destination import (
                    UploadDestinationError,
                    assert_upload_publication_authorized,
                )

                details = job.step_details or {}
                scientific_rows = (
                    (details.get("assay_ingest") or {}).get("assay_results_created", 0)
                    if payload.kind == "assay"
                    else (details.get("curate") or {}).get("rows_curated", 0)
                )
                if job.status != IngestionJobStatus.COMPLETED:
                    raise CurationValidationError(job.error_message or "Ingestion failed")
                if not scientific_rows:
                    raise UploadDestinationError("Upload produced no scientific results")
                self._publish_terminal_result(job, ctx)
                details = dict(job.step_details or {})
                details["result"] = {
                    **details["result"],
                    "destination": bound_destination.model_dump(mode="json"),
                }
                job.step_details = details
                assert_upload_publication_authorized(self._db, prepared_destination.context.actor)
                self._publish(job, claim, lease)
                return result
            if payload.kind in {"ingest", "assay", "reprocess"}:
                self._assert_plain_upload_authority(job, payload)
        except LeaseLostError:
            self._rollback()
            raise
        except Exception as exc:
            # Before any rollback: the pipeline flushed its failure state without
            # committing, so rolling back is what discards it (#650).
            envelope = capture_failure_envelope(job, exc, attempt=attempt)
            single_attempt = single_attempt_job(job)
            failed_action = (
                exc.action if single_attempt and isinstance(exc, RemapMetricError) else None
            )
            # A remap that failed inside its scientific savepoint keeps the failed action
            # the handler recorded after that savepoint rolled back.
            if failed_action is None:
                self._rollback()
            if single_attempt:
                envelope = replace(
                    envelope,
                    code=REMAP_FAILED_CODE,
                    message=safe_failure_message(REMAP_FAILED_CODE, {}),
                )
                if failed_action is not None:
                    self._store_curation_action_id(job, failed_action)
                else:
                    log_event(
                        self._db,
                        ctx=AuditContext.from_worker(job.actor, job_id=job.id),
                        action=AuditAction.UPDATE,
                        target_type=TargetType.INGESTION_JOB,
                        target_id=str(job.id),
                        workspace_id=UUID((job.step_details or {})["worker"]["workspace_id"]),
                        after=envelope.as_error_detail(),
                        idempotency_key=f"{job.id}:{attempt}:failed",
                    )
            self._release(job, claim, lease, envelope)
            raise
        if job.status == IngestionJobStatus.FAILED:
            # The pipeline closed out an empty generation itself; what it demoted commits.
            failure = CurationValidationError(job.error_message or "Ingestion failed")
            envelope = capture_failure_envelope(job, failure, attempt=attempt)
            self._release(job, claim, lease, envelope)
            released = self._db.get_one(IngestionJob, job.id, populate_existing=True)
            self._db.expunge(released)
            return released
        if job.status == IngestionJobStatus.COMPLETED:
            self._publish_terminal_result(job, ctx)
        self._publish(job, claim, lease)
        return result

    def _assert_plain_upload_authority(self, job: IngestionJob, payload: WorkerJobPayload) -> None:
        queued = self._db.get_one(Job, job.id)
        if queued.receipt_id is None:
            return
        if (
            payload.kind == "reprocess"
            and self._db.scalar(
                select(CommandReceipt.operation).where(CommandReceipt.id == queued.receipt_id)
            )
            != "uploads.create"
        ):
            return
        if not initiating_workspace_is_authorized(self._db, queued, "technician"):
            code = "authority_revoked"
            job.error_detail = None
            raise CodedIngestionInputError(safe_failure_message(code, {}), code=code)

    def _hold(self, lease: AttemptLease) -> None:
        """Hold the claimed job row for the whole scientific transaction.

        FOR KEY SHARE conflicts with the reaper's FOR UPDATE but not with a heartbeat's
        FOR NO KEY UPDATE, so a live attempt is never reaped while its transaction is
        open (#639).

        Raises:
            LeaseLostError: The claim no longer holds the job.
        """
        held = self._db.execute(
            text("SELECT 1 FROM jobs WHERE id = :job_id AND lease_token = :token FOR KEY SHARE"),
            {"job_id": lease.job_id, "token": lease.token},
        ).first()
        if held is None:
            raise LeaseLostError(f"Ingestion job {lease.job_id} is no longer held by this claim")

    def _publish(self, job: IngestionJob, claim: JobClaim, lease: AttemptLease) -> None:
        """Publish the generation's terminal status and end its job as succeeded.

        Raises:
            LeaseLostError: The claim was lost, its lease ran out or it was refused, so
                the scientific transaction is rolled back and nothing is published.
        """
        science_bounds = self._db.execute(
            text("SELECT current_setting('statement_timeout'), current_setting('lock_timeout')")
        ).one()
        try:
            job_queue.publishable(self._db, claim)
        except JobRefused as refused:
            self._rollback()
            state = job_queue.release(self._db, claim, refused.code)
            self._commit()
            raise LeaseLostError(
                f"Ingestion job {claim.job_id} was refused publication ({refused.code}); "
                f"its job is now {state}"
            ) from refused
        if not fenced_job_move(
            self._db,
            lease,
            target=job.status,
            actor=IngestionActor.PIPELINE,
            values=self._attempt_values(job),
        ):
            self._rollback()
            raise LeaseLostError(f"Ingestion job {claim.job_id} is no longer held by this claim")
        job_queue.finish(self._db, claim, JobState.SUCCEEDED)
        # publishable and finish bound the transaction by the control timeouts; COMMIT
        # runs the generation's deferred checks, which keep the science's bounds.
        self._db.execute(
            text(
                "SELECT set_config('statement_timeout', :statement, true),"
                " set_config('lock_timeout', :lock, true)"
            ),
            {"statement": science_bounds[0], "lock": science_bounds[1]},
        )
        self._commit()

    def _release(
        self,
        job: IngestionJob,
        claim: JobClaim,
        lease: AttemptLease,
        envelope: FailureEnvelope,
    ) -> None:
        """Record one attempt's failure on its generation and release its job.

        The job's state after the release decides the generation's status, through the
        kind's ``settled`` hook in this transaction.

        Raises:
            LeaseLostError: The claim no longer holds the job, so nothing is recorded.
        """
        if job_queue.leased(self._db, claim) is None:
            self._rollback()
            # Without this the successor's fence is the only thing logged and the
            # failure it replaced is never reported anywhere.
            logger.error(
                "Ingestion job %s was reclaimed before this attempt could record %s: %s",
                claim.job_id,
                envelope.error_type,
                envelope.internal_message,
            )
            raise LeaseLostError(f"Ingestion job {claim.job_id} is no longer held by this claim")
        if envelope.code not in FAILURE_POLICIES:
            # The default applies, which is the most permissive cell in the table.
            logger.warning(
                "Ingestion job %s failed with code %r, which has no declared retry policy",
                job.id,
                envelope.code,
            )
        job.last_error_at = database_now(self._db)
        job.last_error_type = envelope.error_type
        job.last_error_message = envelope.internal_message
        job.error_message = envelope.message
        job.error_detail = envelope.as_error_detail()
        self._db.execute(
            update(IngestionJob)
            .where(IngestionJob.id == lease.job_id, holds_lease(lease))
            .values(self._attempt_values(job))
            .execution_options(synchronize_session=False)
        )
        _note_upload_failure(self._db, job, code=envelope.code, context=envelope.context)
        if policy_for(envelope.code).automatic_retry:
            state = job_queue.release(self._db, claim, envelope.code)
        else:
            state = job_queue.finish(self._db, claim, JobState.FAILED, error_code=envelope.code)
        self._commit()
        logger.info(
            "Ingestion job %s failed with %s; its job is now %s", job.id, envelope.code, state
        )

    @staticmethod
    def _attempt_values(job: IngestionJob) -> dict[str, object]:
        return {name: getattr(job, name) for name in _ATTEMPT_COLUMNS}

    def _replaces_completed(self, job: IngestionJob, payload: WorkerJobPayload) -> bool:
        """Return whether an operator retry must replace the source's completed generation.

        Run as a first ingestion, the retry would publish a second generation beside the
        canonical one, and the deduplication that skips an automatic duplicate would mark
        the operator's retry superseded without running it.
        """
        if not payload.operator_retry:
            return False
        return bool(
            self._db.scalar(
                select(
                    exists().where(
                        IngestionJob.data_source_id == job.data_source_id,
                        IngestionJob.id != job.id,
                        IngestionJob.status == IngestionJobStatus.COMPLETED,
                    )
                )
            )
        )

    def _publish_terminal_result(self, job: IngestionJob, ctx: AuditContext) -> None:
        """Publish result metadata and the run revision in the science transaction."""
        get = self._db.get
        data_source = get(DataSource, job.data_source_id)
        if data_source is None:
            return
        run = get(Run, data_source.run_id)
        if run is None or data_source.workspace_id is None:
            raise CurationValidationError(f"Ingestion job {job.id} cannot resolve its owned run")
        revisions = bump_run_data_revisions(
            self._db,
            workspace_id=data_source.workspace_id,
            run_ids=[run.id],
        )
        data_revision = revisions[0].data_revision
        uploaded_file = (
            get(UploadedFile, data_source.uploaded_file_id)
            if data_source.uploaded_file_id is not None
            else None
        )
        details = dict(job.step_details or {})
        parse = _step(details, "parse")
        normalize = _step(details, "normalize")
        assay = _step(details, "assay_ingest")
        existing_metadata: dict[str, Any] = (
            dict(uploaded_file.upload_metadata or {}) if uploaded_file is not None else {}
        )
        variables = parse.get("variables")
        if not isinstance(variables, list):
            variables = []
        time_ranges = {
            str(variable["column_name"]): list(variable["time_range"])
            for variable in variables
            if isinstance(variable, dict)
            and variable.get("column_name")
            and isinstance(variable.get("time_range"), list)
        }
        columns = parse.get("original_columns") or assay.get("original_columns")
        if not isinstance(columns, list):
            columns = existing_metadata.get("original_columns", [])
        raw_status = normalize.get("resolution_status")
        if not isinstance(raw_status, dict):
            raw_status = existing_metadata.get("resolution_status") or {}
        status = ResolutionStatus.model_validate(raw_status)
        resolution_status = status.model_dump()
        unresolved = status.unresolved
        warnings: list[str] = []
        if unresolved:
            warnings.append(f"Left {len(unresolved)} columns unresolved for mapping review")
        unresolved_units = normalize.get("unresolved_units")
        if isinstance(unresolved_units, dict):
            for reason, sentence in _UNIT_NOTICE_SENTENCES.items():
                uncurated = [
                    column
                    for column in unresolved_units.get("columns") or []
                    if column.get("reason", "unresolved") == reason
                ]
                rows = sum(column.get("row_count") or 0 for column in uncurated)
                if rows:
                    warnings.append(
                        f"Left {rows} rows in {len(uncurated)} columns uncurated: {sentence}"
                    )
        replay = _step(details, "curation_replay")
        orphaned_action_ids = replay.get("orphaned_action_ids")
        if isinstance(orphaned_action_ids, list) and orphaned_action_ids:
            warnings.append(
                "curation_orphaned: " + ",".join(str(value) for value in orphaned_action_ids)
            )
        rows_processed = processed_row_count(details) or 0
        filename = uploaded_file.filename if uploaded_file is not None else data_source.source_name
        result = {
            "file_id": str(uploaded_file.id) if uploaded_file is not None else None,
            "run_id": str(run.id),
            "data_revision": data_revision,
            "filename": filename,
            "rows_processed": rows_processed,
            "columns_detected": [str(column) for column in columns],
            "time_ranges": time_ranges or existing_metadata.get("time_ranges", {}),
            "resolution_status": resolution_status,
            "skipped_measurements": unresolved,
            "warnings": warnings,
        }
        details["result"] = result
        job.step_details = details
        complete_ingestion_artifacts(
            self._db,
            run,
            uploaded_file,
            existing_metadata,
            rows_processed,
            result,
            resolution_status,
            ctx,
        )

    def _commit(self) -> None:
        """Commit the worker session."""
        self._db.commit()

    def _rollback(self) -> None:
        """Roll back the worker session.

        Raises:
            AttemptRollbackError: The rollback failed, so what the session's connection
                still holds is unknown.
        """
        try:
            self._db.rollback()
        except SQLAlchemyError as exc:
            raise AttemptRollbackError("The ingestion worker session did not roll back") from exc

    def _validate_job_workspace(
        self,
        job: IngestionJob,
        payload: WorkerJobPayload,
    ) -> None:
        """Reject jobs whose immutable workspace snapshot drifted from the source."""
        if payload.workspace_id is None:
            raise WorkerPayloadError(f"Ingestion job {job.id} has no workspace snapshot")
        source = self._db.get(DataSource, job.data_source_id)
        if source is None or source.workspace_id is None:
            raise WorkerPayloadError(f"Ingestion job {job.id} source has no workspace owner")
        try:
            payload_workspace_id = UUID(payload.workspace_id)
        except (TypeError, ValueError) as exc:
            raise WorkerPayloadError(
                f"Ingestion job {job.id} has an invalid workspace snapshot"
            ) from exc
        if source.workspace_id != payload_workspace_id:
            raise WorkerPayloadError(
                f"Ingestion job {job.id} workspace snapshot does not match its source"
            )

    def _run_remap_metric(
        self,
        job: IngestionJob,
        payload: WorkerJobPayload,
        ctx: AuditContext,
    ) -> CurationAction:
        if (
            payload.mapping_id in (None, "")
            or payload.reason in (None, "")
            or payload.measurement_type_code in (None, "")
        ):
            raise WorkerPayloadError(f"Ingestion job {job.id} has incomplete remap payload")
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
        if payload.action_id in (None, "") or payload.reason in (None, ""):
            raise WorkerPayloadError(f"Ingestion job {job.id} has incomplete reverse-remap payload")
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


def _uploaded_file(db: Session, job: IngestionJob) -> UploadedFile | None:
    """Return the processing upload a generation reads, or None when there is none."""
    get = db.get
    data_source = get(DataSource, job.data_source_id)
    if data_source is None or data_source.uploaded_file_id is None:
        return None
    uploaded_file = get(UploadedFile, data_source.uploaded_file_id)
    if uploaded_file is None:
        logger.error(
            "Ingestion job %s references uploaded file %s, which no longer "
            "exists; the upload stays in processing",
            job.id,
            data_source.uploaded_file_id,
        )
        return None
    # A `completed` upload belongs to a prior canonical generation, which the
    # empty-replacement rule of `docs/contracts/ingestion-worker.md` requires a failed
    # reprocess to leave exactly as it was.
    return uploaded_file if uploaded_file.status == "processing" else None


def _note_upload_failure(
    db: Session, job: IngestionJob, *, code: str, context: Mapping[str, object]
) -> None:
    """Record on the upload why an attempt failed, while the upload stays `processing`.

    The cause comes from the failure code, never from the exception: a duplicate upload
    of a failed file returns it as a warning, and exception text carries server paths,
    SQL and bound parameters (#650). A later attempt that curates rows clears it and
    restores a demoted upload, through `restore_demoted_ingestion_artifacts` and
    `_publish_terminal_result`.
    """
    uploaded_file = _uploaded_file(db, job)
    if uploaded_file is not None:
        uploaded_file.upload_metadata = {
            **(uploaded_file.upload_metadata or {}),
            "ingestion_error": safe_failure_message(code, context),
            "ingestion_error_code": code,
        }


def _claimed(db: Session, job: Job) -> None:
    """Stamp the claimed job's generation and clear its last attempt's failure."""
    db.execute(
        update(IngestionJob)
        .where(IngestionJob.id == job.id)
        .values(
            current_step="claimed",
            release=running_release(),
            failure_kind=None,
            completed_at=None,
            last_error_at=None,
            last_error_type=None,
            last_error_message=None,
            # The release reads `error_detail` to tell an attempt's own failure from a
            # reaped claim, so a previous attempt's detail left here would mislead it.
            error_message=None,
            error_detail=None,
        )
        .execution_options(synchronize_session=False)
    )


def _settled(db: Session, job: Job, code: str) -> None:
    """Record why a released job's claim ended, and dead-letter its generation with it.

    A claim that recorded no failure of its own was reaped or refused; the generation
    then gets the expired lease as its failure. A requeued job's generation stays
    `pending`.

    Raises:
        RuntimeError: The generation of a job that ended is not `pending`, which its
            job's trigger forbids.
    """
    generation = db.execute(
        select(IngestionJob)
        .where(IngestionJob.id == job.id)
        .execution_options(populate_existing=True)
    ).scalar_one()
    public_code = LEASE_EXPIRED_CODE if code == JobRefusal.LEASE_EXPIRED else code
    unreported = generation.error_detail is None
    message = safe_failure_message(public_code, {})
    values: dict[str, object] = {}
    if unreported:
        values["error_message"] = message
    if job.state == JobState.QUEUED:
        values["failure_kind"] = (
            "expired_lease" if code == JobRefusal.LEASE_EXPIRED else "transient"
        )
        values["completed_at"] = None
        for name, value in values.items():
            setattr(generation, name, value)
    else:
        exhausted = code == JobRefusal.LEASE_EXPIRED or policy_for(public_code).automatic_retry
        values["failure_kind"] = "exhausted" if exhausted else "permanent"
        values["completed_at"] = database_now(db)
        if unreported:
            # Nothing else writes the envelope `GET /ingestions/{job_id}` reads; without
            # it that resource shows a null code while the upload names the cause (#650).
            values["error_detail"] = {
                "code": public_code,
                "step": generation.current_step,
                "message": message,
            }
            _note_upload_failure(db, generation, code=public_code, context={})
        uploaded_file = _uploaded_file(db, generation)
        if uploaded_file is not None:
            uploaded_file.status = "failed"
        moved = transition(
            db,
            INGESTION_JOB,
            IngestionJob.status,
            where=IngestionJob.id == job.id,
            source=IngestionJobStatus.PENDING,
            target=IngestionJobStatus.DEAD_LETTER,
            actor=IngestionActor.WORKER,
            values=values,
        )
        if moved is None:
            raise RuntimeError(f"Ingestion job {job.id} ended without a pending generation")
    db.flush()


class _AutomaticRetry:
    """The failure codes whose declared policy retries automatically."""

    def __contains__(self, code: object) -> bool:
        return isinstance(code, str) and policy_for(code).automatic_retry


def _run(
    claim: JobClaim,
    *,
    stop: threading.Event,
    wall_deadline_monotonic: float | None,
    database_url: str | None = None,
) -> None:
    """Run one claim on its own worker engine, which carries the science's timeouts.

    Raises:
        JobRefused: The attempt failed. Its job is already released when the attempt
            recorded the failure; the loop's release frees a claim it still holds.
        AttemptRollbackError: The session did not roll back, which ends the loop's
            thread and with it the worker process.
    """
    engine = create_worker_engine(database_url)
    try:
        with Session(engine, autoflush=False) as db:
            worker = IngestionWorker(db, heartbeat_session_factory=sessionmaker(bind=engine))
            try:
                worker.run_claim(claim, actor="ingestion-worker")
            except LeaseLostError as exc:
                logger.warning("Ingestion job %s lost its claim: %s", claim.job_id, exc)
            except AttemptRollbackError:
                raise
            except Exception as exc:  # noqa: BLE001 - any attempt failure ends the claim, not the loop
                logger.exception("Ingestion job %s attempt failed", claim.job_id)
                raise JobRefused(UNCLASSIFIED_FAILURE_CODE) from exc
    finally:
        engine.dispose()


def _configure(kind: JobKind) -> JobKind:
    """Return the kind with the lease the environment sets."""
    lease_seconds = env_int(
        "INGESTION_WORKER_LEASE_SECONDS",
        default=kind.lease_seconds,
        minimum=0,
        blank="default",
    )
    return replace(kind, policy=replace(kind.policy, lease_seconds=lease_seconds))


INGESTION_KIND = register_kind(
    JobKind(
        name=INGESTION_JOB_KIND,
        body=_run,
        policy=_POLICY,
        retryable=_AutomaticRetry(),
        claimed=_claimed,
        settled=_settled,
        poll_seconds=5.0,
        poll_setting="INGESTION_WORKER_POLL_SECONDS",
        finishes_on_stop=True,
        heartbeat_failure_exits=True,
        configure=_configure,
    )
)


def ingestion_loop(engine: Engine, kind: JobKind = INGESTION_KIND, **loop) -> KindLoop:
    """Return the worker's loop for ``kind`` on ``engine``; its attempts use that database."""
    url = engine.url.render_as_string(hide_password=False)
    return KindLoop(engine, replace(kind, body=partial(kind.body, database_url=url)), **loop)
