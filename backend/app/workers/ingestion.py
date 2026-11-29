"""Single-process ingestion worker backed by IngestionJob rows."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Generator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Callable, Literal
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from sqlalchemy import exists, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker

from app.core.clock import statement_time, database_now
from app.core.attempt_policies import (
    DEFAULT_POLICY,
    FAILURE_POLICIES,
    FAMILY_POLICIES,
    LEASE_EXPIRED_CODE,
    RetryPolicy,
)
from app.core.release import running_release
from app.core.ingestion_status import (
    INGESTION_FAILED,
    INGESTION_JOB,
    IngestionActor,
    IngestionJobStatus,
)
from app.models.domain import (
    AuditAction,
    CurationAction,
    TargetType,
    DataSource,
    IngestionJob,
    MetricMapping,
    Run,
    UploadedFile,
)
from app.services.attempt_lease import (
    LEASE_WRITE_LOCK_TIMEOUT_MS,
    AttemptLease,
    AttemptProgress,
    LeaseLostError,
    bound_lease_session,
    fenced_job_move,
)
from app.services.audit_context import AuditContext
from app.services.audit import log_event
from app.services.command_receipts import CommandContext
from app.services.curation.remap_handler import RemapHandler, RemapTarget
from app.services.curation_errors import (
    CodedCurationError,
    CurationConflictError,
    CurationNotFoundError,
    CurationValidationError,
    RemapMetricError,
)
from app.services.ingestion_artifacts import reopen_failed_upload
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.unit_resolution import UNIT_NOTICE_REASONS
from app.workers.failure_envelope import FailureEnvelope, capture_failure_envelope
from app.workers.ingestion_result import complete_ingestion_artifacts
from app.workers.thread_death import WORKER_FATAL_EXIT_CODE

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

INGESTION_NOTIFY_CHANNEL = "fermplot_ingestion_jobs"
LISTENER_APPLICATION_NAME = "fermplot-ingestion-listener"
LISTENER_MAX_BACKOFF_SECONDS = 60.0
LISTENER_MAX_BACKOFF_EXPONENT = 16
LISTENER_CONNECT_TIMEOUT_SECONDS = 10

# The fenced move writes all of these with the status, so a column left out here
# is a column a queue attempt can never change.
_ATTEMPT_COLUMNS = (
    "current_step",
    "step_details",
    "error_message",
    "error_detail",
    "job_attempt",
    "lease_owner",
    "lease_token",
    "lease_expires_at",
    "heartbeat_at",
    "claimed_at",
    "available_at",
    "started_at",
    "completed_at",
    "terminal_failure",
    "failure_kind",
    "last_error_at",
    "last_error_type",
    "last_error_message",
    "actor",
)

WorkerJobKind = Literal["ingest", "reprocess", "remap_metric", "reverse_remap", "assay"]
SINGLE_ATTEMPT_KINDS = frozenset({"remap_metric", "reverse_remap"})
REMAP_FAILED_CODE = "remap_metric_reprocess_failed"


class WorkerPayloadError(CodedCurationError):
    """A queued payload no attempt of this job can execute.

    Coded rather than plain, because the retry registry decides on the code: every
    attempt reads the same immutable payload, so retrying refuses again (#661).
    """

    code = "invalid_worker_payload"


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
    destination_intent_id: str | None = None
    operator_retry: bool = False

    def as_dict(self) -> dict[str, object]:
        """Serialize payload fields for JSON storage."""
        payload = {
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
        if self.destination_intent_id is not None:
            payload["destination_intent_id"] = self.destination_intent_id
        if self.operator_retry:
            payload["operator_retry"] = True
        return payload


def _worker_payload(job: IngestionJob) -> WorkerJobPayload:
    details = job.step_details or {}
    raw_payload = details.get("worker") if isinstance(details, dict) else None
    if not isinstance(raw_payload, dict):
        raise WorkerPayloadError(f"Ingestion job {job.id} has no worker payload")
    kind = raw_payload.get("kind")
    if kind not in {"ingest", "reprocess", "remap_metric", "reverse_remap", "assay"}:
        raise WorkerPayloadError(
            f"Ingestion job {job.id} has unsupported worker kind {kind!r}"
        )
    destination_intent_id = raw_payload.get("destination_intent_id")
    if destination_intent_id is not None:
        try:
            UUID(destination_intent_id)
        except (ValueError, TypeError, AttributeError) as exc:
            raise WorkerPayloadError("Invalid upload destination identity") from exc
        if kind not in {"ingest", "assay"}:
            raise WorkerPayloadError("Unsupported upload destination job kind")
    return WorkerJobPayload(
        kind=kind,
        destination_intent_id=destination_intent_id,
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
        operator_retry=raw_payload.get("operator_retry") is True,
    )


def _set_worker_payload(job: IngestionJob, payload: WorkerJobPayload) -> None:
    details = dict(job.step_details or {})
    details["worker"] = payload.as_dict()
    job.step_details = details


def single_attempt_job(job: IngestionJob) -> bool:
    """Return whether the job is a remap or its reversal, which runs once and is never retried."""
    worker = (job.step_details or {}).get("worker")
    return isinstance(worker, dict) and worker.get("kind") in SINGLE_ATTEMPT_KINDS


def _finish_enqueue(db: Session, job: IngestionJob) -> IngestionJob:
    """Flush a queued row and publish a transaction-scoped wake-up hint."""
    db.add(job)
    db.flush()
    execute = getattr(db, "execute", None)
    get_bind = getattr(db, "get_bind", None)
    bind = get_bind() if callable(get_bind) else None
    dialect_name = getattr(getattr(bind, "dialect", None), "name", None)
    if callable(execute) and dialect_name == "postgresql":
        execute(
            text("SELECT pg_notify(:channel, :payload)"),
            {"channel": INGESTION_NOTIFY_CHANNEL, "payload": str(job.id)},
        )
    return job


def _job_workspace_id(
    db: Session,
    data_source_id: str | UUID,
    requested_workspace_id: str | UUID | None,
) -> str:
    """Snapshot and validate the source workspace for queued work."""
    data_source = db.get(DataSource, data_source_id)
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
    timezone_name: str | None,
    actor: str,
    workspace_id: str | UUID | None = None,
    destination_intent_id: UUID | None = None,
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
            destination_intent_id=str(destination_intent_id) if destination_intent_id else None,
        ),
    )
    return _finish_enqueue(db, job)


def enqueue_assay_ingestion_job(
    db: Session,
    *,
    file_path: str,
    data_source_id: str,
    run_id: str,
    timezone_name: str | None,
    actor: str,
    workspace_id: str | UUID | None = None,
    destination_intent_id: UUID | None = None,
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
            destination_intent_id=str(destination_intent_id) if destination_intent_id else None,
        ),
    )
    return _finish_enqueue(db, job)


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
    return _finish_enqueue(db, job)


def enqueue_audited_reprocess_job(
    db: Session, context: CommandContext, source: DataSource
) -> IngestionJob:
    """Create a pending reprocess job for a command and stage its audit row."""
    job = enqueue_reprocess_job(
        db,
        data_source_id=str(source.id),
        actor=context.actor.display_name or str(context.actor.id),
        workspace_id=source.workspace_id,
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
    """Create a pending single-attempt metric-remap job for worker execution."""
    job = IngestionJob(
        data_source_id=mapping.data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
        max_attempts=1,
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
    return _finish_enqueue(db, job)


def enqueue_reverse_remap_job(
    db: Session,
    *,
    action: CurationAction,
    actor: str,
    reason: str,
    workspace_id: str | UUID | None = None,
) -> IngestionJob:
    """Create a pending single-attempt remap reversal job for worker execution."""
    data_source_id = (action.audit_target_metadata or {}).get("data_source_id")
    if not data_source_id:
        raise CurationValidationError(f"CurationAction {action.id} does not include data_source_id")
    job = IngestionJob(
        data_source_id=data_source_id,
        status="pending",
        current_step="queued",
        step_details={},
        actor=actor,
        max_attempts=1,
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
    return _finish_enqueue(db, job)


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


def _step(details: Mapping[str, object], name: str) -> dict:
    """Return one pipeline step's recorded details, or an empty mapping when it has none."""
    step = details.get(name)
    return step if isinstance(step, dict) else {}


def listener_dsn(bind: object) -> str | None:
    """Return the libpq DSN of a bind's database, or None for a non-PostgreSQL bind."""
    url = getattr(bind, "url", None)
    backend_name = getattr(url, "get_backend_name", None)
    if url is None or not callable(backend_name) or backend_name() != "postgresql":
        return None
    # hide_password=False: libpq cannot authenticate with a masked password.
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def _open_listener_connection(dsn: str) -> psycopg.Connection:
    """Open the worker's own notification connection, outside any SQLAlchemy pool."""
    # autocommit: PostgreSQL delivers notifications to a backend only between
    # transactions. connect_timeout and keepalives: this runs on the loop thread, so
    # libpq's default of waiting forever stops the poll, the reaper and the shutdown
    # check with it, and a half-open socket delivers nothing and never raises.
    return psycopg.connect(
        dsn,
        autocommit=True,
        application_name=LISTENER_APPLICATION_NAME,
        connect_timeout=LISTENER_CONNECT_TIMEOUT_SECONDS,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=3,
    )


def _close_listener(connection: psycopg.Connection | None) -> None:
    """Release a listener connection, if one was opened."""
    if connection is not None:
        connection.close()


class IngestionQueueWakeup:
    """Wait for PostgreSQL notifications while retaining polling correctness."""

    def __init__(
        self,
        dsn: str | None,
        *,
        poll_seconds: float = 5.0,
        connect: Callable[[str], psycopg.Connection] | None = None,
    ) -> None:
        self._dsn = dsn
        self._poll_seconds = poll_seconds
        self._connect = connect or _open_listener_connection
        self._connection: psycopg.Connection | None = None
        self._failures = 0
        self._retry_after = 0.0

    def wait(self) -> bool:
        """Return true for a hint, false when the periodic poll timer expires."""
        connection = self._listener()
        if connection is not None:
            try:
                # closing(): the generator holds the connection lock until it is
                # finalized, and close() would then block behind an abandoned one.
                with closing(
                    connection.notifies(timeout=self._poll_seconds, stop_after=1)
                ) as notifications:
                    woken = next(notifications, None) is not None
            except (psycopg.Error, OSError):
                logger.warning(
                    "Ingestion listener dropped; polling until it resubscribes",
                    exc_info=self._failures == 0,
                )
                self._discard()
            else:
                # Only a wait that completed clears the backoff. A server that
                # accepts LISTEN and then drops every wait would otherwise reset the
                # counter on each resubscribe and churn one connection per poll.
                self._failures = 0
                return woken
        time.sleep(self._poll_seconds)
        return False

    def close(self) -> None:
        """Unsubscribe and release the listener connection."""
        connection = self._connection
        self._connection = None
        if connection is None:
            return
        try:
            connection.execute(
                sql.SQL("UNLISTEN {}").format(sql.Identifier(INGESTION_NOTIFY_CHANNEL))
            )
        except (psycopg.Error, OSError):
            logger.warning("Ingestion listener could not unsubscribe", exc_info=True)
        finally:
            _close_listener(connection)

    def _listener(self) -> psycopg.Connection | None:
        """Return the subscribed connection, reconnecting when the backoff has elapsed."""
        if self._connection is not None:
            return self._connection
        if self._dsn is None or time.monotonic() < self._retry_after:
            return None
        connection = None
        try:
            connection = self._connect(self._dsn)
            connection.execute(
                sql.SQL("LISTEN {}").format(sql.Identifier(INGESTION_NOTIFY_CHANNEL))
            )
        except (psycopg.Error, OSError):
            logger.warning(
                "Ingestion listener could not subscribe; polling until it can",
                exc_info=self._failures == 0,
            )
            _close_listener(connection)
            self._back_off()
            return None
        except BaseException:
            _close_listener(connection)
            raise
        if self._failures:
            logger.info(
                "Ingestion listener resubscribed to %s after %d failed attempt(s)",
                INGESTION_NOTIFY_CHANNEL,
                self._failures,
            )
        self._connection = connection
        return connection

    def _discard(self) -> None:
        connection = self._connection
        self._connection = None
        _close_listener(connection)
        self._back_off()

    def _back_off(self) -> None:
        self._failures += 1
        # Clamp the exponent, not only the result: a long outage reaches an exponent
        # that overflows a float before min() ever sees it.
        delay = 2.0 ** min(self._failures - 1, LISTENER_MAX_BACKOFF_EXPONENT)
        self._retry_after = time.monotonic() + min(delay, LISTENER_MAX_BACKOFF_SECONDS)


class IngestionWorker:
    """Claim and execute queued ingestion jobs in-process."""

    def __init__(
        self,
        db: Session,
        *,
        pipeline_cls: type[IngestionPipeline] = IngestionPipeline,
        worker_id: str | None = None,
        lease_seconds: int = FAMILY_POLICIES["ingestion"].lease_seconds,
        heartbeat_session_factory: Callable[[], Session] | None = None,
    ) -> None:
        self._db = db
        self._pipeline_cls = pipeline_cls
        self._worker_id = worker_id or f"ingestion-worker:{uuid4()}"
        self._lease_seconds = lease_seconds
        self._heartbeat_session_factory = heartbeat_session_factory
        if self._heartbeat_session_factory is None:
            bind = db.get_bind() if hasattr(db, "get_bind") else None
            # An Engine only: a factory derived from a Connection would share this
            # session's transaction, so a progress commit would end the scientific
            # one mid-attempt.
            if isinstance(bind, Engine):
                self._heartbeat_session_factory = sessionmaker(bind=bind)
        if self._heartbeat_session_factory is None:
            # Silence here is the failure mode: every heartbeat and progress write
            # is skipped while the attempt still publishes, so its lease looks dead
            # to the reaper for the whole run (#639).
            logger.warning(
                "Ingestion worker %s has no separate session; it cannot renew a "
                "lease or commit progress while an attempt runs",
                self._worker_id,
            )

    def claim_next(self) -> IngestionJob | None:
        """Commit a lease for the oldest eligible job and return it."""
        query = (
            self._db.query(IngestionJob)
            .filter(
                IngestionJob.status == IngestionJobStatus.PENDING,
                IngestionJob.terminal_failure.is_(False),
                IngestionJob.available_at <= statement_time(),
                ~IngestionJob.attempts_exhausted(),
            )
            .order_by(IngestionJob.created_at.asc(), IngestionJob.id.asc())
        )
        if hasattr(query, "with_for_update"):
            query = query.with_for_update(skip_locked=True)
        job = query.first()
        if job is None:
            self._rollback()
            return None
        self._record_claim(job)
        self._commit()
        return job

    def _record_claim(self, job: IngestionJob) -> None:
        """Record an owner-scoped worker lease and attempt."""
        claimed_at = database_now(self._db)
        job.job_attempt = (job.job_attempt or 0) + 1
        job.status = "running"
        job.current_step = "claimed"
        job.lease_owner = self._worker_id
        job.release = running_release()
        job.lease_token = uuid4()
        job.claimed_at = claimed_at
        job.heartbeat_at = claimed_at
        job.lease_expires_at = claimed_at + timedelta(seconds=self._lease_seconds)
        job.terminal_failure = False
        job.failure_kind = None
        job.completed_at = None
        job.last_error_at = None
        job.last_error_type = None
        job.last_error_message = None
        # The envelope reads `error_detail` to find this attempt's code, so a
        # previous attempt's detail left here would decide this attempt's retry.
        job.error_message = None
        job.error_detail = None
        self._db.flush()

    def heartbeat(self, job_id: UUID, lease_token: UUID) -> bool:
        """Renew this worker's lease in an independently committed session.

        Returns:
            Whether the fence matched, so this attempt still owns the job. A
            missing token would render as ``lease_token IS NULL`` and match no
            leased row, which is why it is required rather than defaulted.
        """
        if self._heartbeat_session_factory is None:
            raise RuntimeError("A separate heartbeat session is unavailable")
        heartbeat_db = self._heartbeat_session_factory()
        try:
            bound_lease_session(heartbeat_db)
            now = database_now(heartbeat_db)
            updated = (
                heartbeat_db.query(IngestionJob)
                .filter(
                    IngestionJob.id == job_id,
                    IngestionJob.status == "running",
                    IngestionJob.lease_owner == self._worker_id,
                    IngestionJob.lease_token == lease_token,
                )
                .update(
                    {
                        "heartbeat_at": now,
                        "lease_expires_at": now
                        + timedelta(seconds=self._lease_seconds),
                    },
                    synchronize_session=False,
                )
            )
            heartbeat_db.commit()
            return updated == 1
        finally:
            heartbeat_db.close()

    def reap_expired_leases(self) -> int:
        """Return expired attempts to the queue or dead-letter exhausted jobs."""
        query = self._db.query(IngestionJob).filter(
            IngestionJob.status == "running",
            IngestionJob.lease_expires_at.is_not(None),
            IngestionJob.lease_expires_at <= statement_time(),
        )
        if hasattr(query, "with_for_update"):
            query = query.with_for_update(skip_locked=True)
        expired = query.all()
        now = database_now(self._db)
        for job in expired:
            message = f"Lease held by {job.lease_owner or 'unknown worker'} expired"
            if job.attempts_exhausted(LEASE_EXPIRED_CODE):
                # No attempt reported this, so nothing else writes the envelope
                # `GET /ingestions/{job_id}` reads; without it that resource shows
                # a null code while the upload names the expired lease (#650).
                job.error_detail = {
                    "code": LEASE_EXPIRED_CODE,
                    "step": job.current_step,
                    "message": message,
                }
                self._dead_letter(job, message, failure_kind="exhausted", now=now)
                # Only here: a requeued lease has recorded no failure of the work,
                # and demoting the upload would hide the cause the next attempt
                # records behind this one.
                self._record_upload_failure(
                    job, code=LEASE_EXPIRED_CODE, context={}, terminal=True
                )
            else:
                self._schedule_retry(job, message, failure_kind="expired_lease", now=now)
        if expired:
            self._commit()
        else:
            self._rollback()
        return len(expired)

    def operator_retry(self, job_id: UUID) -> IngestionJob:
        """Stage the reset of one terminal generation for an explicit operator retry."""
        job = self._db.get(IngestionJob, job_id)
        if job is None:
            raise CurationNotFoundError("IngestionJob", str(job_id))
        if not INGESTION_FAILED.holds(job.status):
            raise CurationConflictError(
                f"Ingestion job {job.id} is not in a terminal failure state",
                "ingestion_job_not_failed",
            )
        if single_attempt_job(job) or (job.error_detail or {}).get("code") == REMAP_FAILED_CODE:
            raise CurationConflictError("Remap jobs cannot be retried", "remap_job_not_retryable")
        job.status = IngestionJobStatus.PENDING
        job.current_step = "operator_retry"
        job.job_attempt = 0
        job.available_at = database_now(self._db)
        job.terminal_failure = False
        job.failure_kind = None
        job.error_message = None
        job.error_detail = None
        job.completed_at = None
        details = dict(job.step_details or {})
        if isinstance(details.get("worker"), dict):
            details["worker"] = {**details["worker"], "operator_retry": True}
            job.step_details = details
        self._clear_lease(job)
        reopen_failed_upload(self._db, job)
        return job

    def run_once(
        self,
        *,
        actor: str | None = None,
        ctx: AuditContext | None = None,
    ) -> IngestionJob | CurationAction | None:
        """Claim and execute one pending job, returning the job if one existed.

        The returned job is detached from this session: it carries the state the
        attempt published, and re-reading the row is the only way to see what a
        later attempt did with it.

        Raises:
            LeaseLostError: When another worker took the job before this attempt
                could write its result, so nothing this attempt produced is
                committed.
        """
        job = self.claim_next()
        if job is None:
            return None
        lease = AttemptLease(
            job_id=job.id,
            owner=self._worker_id,
            token=job.lease_token,
        )
        # Detached: the pipeline's step writes then stay in memory, so the only
        # job-row lock the scientific transaction holds is FOR KEY SHARE, which a
        # heartbeat's plain UPDATE does not conflict with (#639).
        self._db.expunge(job)
        with self._lease_heartbeat(lease):
            return self.run_job(
                job,
                actor=actor,
                ctx=ctx,
                persist_failure=True,
                commit_lifecycle=True,
                lease=lease,
            )

    def _attempt_progress(self, lease: AttemptLease) -> AttemptProgress | None:
        """Build the fenced progress writer for one attempt, when a session exists."""
        if self._heartbeat_session_factory is None:
            return None
        return AttemptProgress(self._heartbeat_session_factory, lease)

    def _key_share_leased_job(self, lease: AttemptLease) -> None:
        """Hold the leased job row for the whole scientific transaction."""
        execute = getattr(self._db, "execute", None)
        if not callable(execute):
            return
        # FOR KEY SHARE conflicts with reap_expired_leases' FOR UPDATE but not with
        # the non-key UPDATE a heartbeat or a progress write issues, so a live
        # attempt is never reassigned while its transaction is open (#639).
        execute(
            text("SELECT 1 FROM ingestion_jobs WHERE id = :job_id FOR KEY SHARE"),
            {"job_id": lease.job_id},
        )

    def _write_attempt_state(
        self,
        db: Session,
        job: IngestionJob,
        lease: AttemptLease,
        *,
        actor: IngestionActor,
        require_unexpired: bool = False,
    ) -> None:
        """Move the job to its in-memory status behind the lease fence, as ``actor``.

        Raises:
            LeaseLostError: When the fence matches no row, so another worker owns
                the job and nothing this attempt produced may be published.
            MoveRefused: When ``actor`` may not move a running job to that status.
        """
        values = {name: getattr(job, name) for name in _ATTEMPT_COLUMNS}
        values["updated_at"] = database_now(db)
        # The science session inherits the worker engine's lock_timeout of 0, so
        # without a bound here publication waits a whole statement_timeout on a job
        # row somebody else is holding. SET LOCAL is safe because this is the last
        # statement before the commit.
        db.execute(text(f"SET LOCAL lock_timeout = {LEASE_WRITE_LOCK_TIMEOUT_MS}"))
        if not fenced_job_move(
            db,
            lease,
            target=job.status,
            actor=actor,
            values=values,
            require_unexpired=require_unexpired,
        ):
            raise LeaseLostError(
                f"Ingestion job {lease.job_id} is no longer leased by {lease.owner} "
                "on this attempt"
            )

    @contextmanager
    def _lease_heartbeat(self, lease: AttemptLease) -> Generator[None]:
        """Renew a claimed lease while its scientific transaction is running."""
        if self._heartbeat_session_factory is None:
            yield
            return

        stopped = threading.Event()
        interval = max(1.0, self._lease_seconds / 3)

        def renew() -> None:
            while not stopped.wait(interval):
                try:
                    if not self.heartbeat(lease.job_id, lease.token):
                        logger.error(
                            "Ingestion worker lost lease for job %s", lease.job_id
                        )
                        return
                except Exception:
                    logger.critical(
                        "Ingestion heartbeat failed for job %s", lease.job_id, exc_info=True
                    )
                    os._exit(WORKER_FATAL_EXIT_CODE)

        heartbeat_thread = threading.Thread(
            target=renew,
            name=f"ingestion-heartbeat-{lease.job_id}",
            daemon=True,
        )
        heartbeat_thread.start()
        try:
            yield
        finally:
            stopped.set()
            heartbeat_thread.join(timeout=interval + 1)
            if heartbeat_thread.is_alive():
                logger.error(
                    "Ingestion heartbeat for job %s outlived its attempt and is "
                    "still holding a database session",
                    lease.job_id,
                )

    def run_until_stopped(
        self,
        should_stop: Callable[[], bool],
        *,
        poll_seconds: float = 5.0,
        actor: str | None = None,
    ) -> None:
        """Process jobs until stopped, using notifications only to shorten polls."""
        get_bind = getattr(self._db, "get_bind", None)
        bind = get_bind() if callable(get_bind) else None
        dsn = listener_dsn(bind)
        if dsn is None:
            logger.warning(
                "Ingestion listener is disabled for this bind; running on the %.1fs "
                "poll timer alone",
                poll_seconds,
            )
        wakeup = IngestionQueueWakeup(dsn, poll_seconds=poll_seconds)
        try:
            while not should_stop():
                try:
                    self.reap_expired_leases()
                    if self.run_once(actor=actor) is None:
                        wakeup.wait()
                except LeaseLostError as exc:
                    logger.warning("Ingestion worker lost its attempt: %s", exc)
                    self._rollback()
                except Exception:
                    # Log before rolling back: a rollback on a dead connection raises
                    # and would replace the failure it was meant to report.
                    logger.exception("Ingestion worker attempt failed")
                    try:
                        self._db.rollback()
                    except SQLAlchemyError:
                        logger.critical(
                            "Ingestion attempt on worker %s could not roll back",
                            self._worker_id, exc_info=True,
                        )
                        os._exit(WORKER_FATAL_EXIT_CODE)
                    time.sleep(poll_seconds)
        finally:
            wakeup.close()

    def run_job(
        self,
        job: IngestionJob,
        *,
        actor: str | None = None,
        ctx: AuditContext | None = None,
        persist_failure: bool = False,
        commit_lifecycle: bool = False,
        lease: AttemptLease | None = None,
    ) -> IngestionJob | CurationAction:
        """Execute a job, committing lifecycle state only for queue-owned attempts."""
        if job.status == IngestionJobStatus.COMPLETED:
            return job
        running = job.status == IngestionJobStatus.RUNNING
        if running and job.lease_owner != self._worker_id:
            raise CurationConflictError(
                f"Ingestion job {job.id} is leased by another worker", "ingestion_job_leased"
            )
        if not running and INGESTION_JOB.move(job.status, IngestionJobStatus.RUNNING) is None:
            raise CurationValidationError(
                f"Ingestion job {job.id} cannot run from status {job.status!r}"
            )
        if not running:
            self._record_claim(job)
            if commit_lifecycle:
                self._commit()
            else:
                self._db.flush()
        attempt = job.job_attempt or 0
        worker_actor = actor or job.actor or "ingestion-worker"
        pipeline_actor = job.actor or worker_actor
        result: IngestionJob | CurationAction = job
        prepared_destination = None
        bound_destination = None
        try:
            payload = _worker_payload(job)
            if payload.destination_intent_id is not None:
                if lease is None or not commit_lifecycle:
                    raise WorkerPayloadError("Destination uploads require a queue-owned attempt")
                from app.services.upload_destination import prepare_upload_destination

                prepared_destination = prepare_upload_destination(
                    self._db, job=job, intent_id=UUID(payload.destination_intent_id),
                    run_id=UUID(payload.run_id),
                )
            if lease is not None:
                self._key_share_leased_job(lease)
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
                progress=self._attempt_progress(lease) if lease is not None else None,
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
                if not payload.file_path or not payload.run_id:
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
                if not payload.file_path or not payload.run_id:
                    raise WorkerPayloadError(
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
                result = self._run_remap_metric(job, payload, ctx)
            elif payload.kind == "reverse_remap":
                result = self._run_reverse_remap(job, payload, ctx)
            else:
                raise WorkerPayloadError(f"Unsupported ingestion job kind {payload.kind!r}")
            if prepared_destination is not None:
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
                if job.status != "completed":
                    raise CurationValidationError(job.error_message or "Ingestion failed")
                if not scientific_rows:
                    raise UploadDestinationError("Upload produced no scientific results")
                if commit_lifecycle:
                    self._publish_terminal_result(job, ctx)
                    details = dict(job.step_details or {})
                    details["result"] = {
                        **details["result"],
                        "destination": bound_destination.model_dump(mode="json"),
                    }
                    job.step_details = details
                self._clear_lease(job)
                assert_upload_publication_authorized(
                    self._db, prepared_destination.context.actor
                )
                if lease is not None:
                    self._write_attempt_state(
                        self._db,
                        job,
                        lease,
                        actor=IngestionActor.PIPELINE,
                        require_unexpired=True,
                    )
                if commit_lifecycle:
                    self._commit()
                else:
                    self._db.flush()
                return result
        except Exception as exc:
            # Before any rollback: the pipeline flushed its failure state without
            # committing, so rolling back is what discards it (#650).
            envelope = capture_failure_envelope(job, exc, attempt=attempt)
            if commit_lifecycle or persist_failure:
                self._record_persistent_failure(
                    job,
                    envelope=envelope,
                    attempt=attempt,
                    lease=lease,
                    exc=exc,
                )
            elif not isinstance(exc, SQLAlchemyError):
                if prepared_destination is not None:
                    self._rollback()
                self._record_failure(job, envelope)
            elif prepared_destination is not None:
                self._rollback()
            raise
        failed = job.status == "failed"
        if failed:
            failure = CurationValidationError(job.error_message or "Ingestion failed")
            self._record_failure(job, capture_failure_envelope(job, failure, attempt=attempt))
        published = commit_lifecycle and job.status == "completed"
        if published:
            self._publish_terminal_result(job, ctx)
        self._clear_lease(job)
        if lease is not None:
            # One statement, immediately before the commit, so the job row's write
            # lock is held from here to commit rather than for the whole attempt
            # (#639).
            self._write_attempt_state(
                self._db,
                job,
                lease,
                actor=IngestionActor.WORKER if failed else IngestionActor.PIPELINE,
                require_unexpired=published,
            )
        if commit_lifecycle:
            self._commit()
        else:
            self._db.flush()
        return result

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
        get = getattr(self._db, "get", None)
        if not callable(get):
            return
        data_source = get(DataSource, job.data_source_id)
        if data_source is None:
            return
        run = get(Run, data_source.run_id)
        if run is None or data_source.workspace_id is None:
            raise CurationValidationError(
                f"Ingestion job {job.id} cannot resolve its owned run"
            )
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
        existing_metadata = (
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
        resolution_status = normalize.get("resolution_status")
        if not isinstance(resolution_status, dict):
            resolution_status = existing_metadata.get("resolution_status") or {
                "resolved": [],
                "auto_created": [],
                "ambiguous": {},
                "fallback": [],
                "unresolved": [],
            }
        unresolved = list(resolution_status.get("unresolved") or [])
        fallback = list(resolution_status.get("fallback") or [])
        warnings: list[str] = []
        if fallback:
            warnings.append(f"Used fallback naming for {len(fallback)} columns")
        if unresolved:
            warnings.append(
                f"Left {len(unresolved)} columns unresolved for mapping review"
            )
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
            self._db, run, uploaded_file, existing_metadata,
            rows_processed, result, resolution_status, ctx,
        )

    def _commit(self) -> None:
        """Commit the worker session."""
        self._db.commit()

    def _rollback(self) -> None:
        """End the read transaction a control read leaves open when it finds no work.

        The session otherwise sits idle in transaction for the whole wait, holding
        ACCESS SHARE on ``ingestion_jobs`` so a migration's ``ALTER TABLE`` queues
        behind an idle worker (#658).
        """
        rollback = getattr(self._db, "rollback", None)
        if callable(rollback):
            rollback()

    def _validate_job_workspace(
        self,
        job: IngestionJob,
        payload: WorkerJobPayload,
    ) -> None:
        """Reject jobs whose immutable workspace snapshot drifted from the source."""
        if payload.workspace_id is None:
            raise WorkerPayloadError(
                f"Ingestion job {job.id} has no workspace snapshot"
            )
        source = self._db.get(DataSource, job.data_source_id)
        if source is None or source.workspace_id is None:
            raise WorkerPayloadError(
                f"Ingestion job {job.id} source has no workspace owner"
            )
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
        if not payload.mapping_id or not payload.reason or not payload.measurement_type_code:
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
        if not payload.action_id or not payload.reason:
            raise WorkerPayloadError(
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

    def _record_failure(self, job: IngestionJob, envelope: FailureEnvelope) -> None:
        """Write one attempt's failure envelope and the retry its failure code selects."""
        now = database_now(self._db)
        policy = envelope.policy
        if envelope.code not in FAILURE_POLICIES:
            # The default applies, which is the most permissive cell in the table.
            logger.warning(
                "Ingestion job %s failed with code %r, which has no declared retry policy",
                job.id,
                envelope.code,
            )
        job.last_error_at = now
        job.last_error_type = envelope.error_type
        job.last_error_message = envelope.internal_message
        job.error_message = envelope.message
        job.error_detail = envelope.as_error_detail()
        exhausted = job.attempts_exhausted(envelope.code)
        self._record_upload_failure(
            job,
            code=envelope.code,
            context=envelope.context,
            terminal=not policy.automatic_retry or exhausted,
        )
        if not policy.automatic_retry:
            self._dead_letter(job, envelope.message, failure_kind="permanent", now=now)
        elif exhausted:
            self._dead_letter(job, envelope.message, failure_kind="exhausted", now=now)
        else:
            self._schedule_retry(
                job,
                envelope.message,
                failure_kind="transient",
                now=now,
                policy=policy,
            )

    def _schedule_retry(
        self,
        job: IngestionJob,
        message: str,
        *,
        failure_kind: str,
        now: datetime,
        policy: RetryPolicy | None = None,
    ) -> None:
        """Return a transiently failed attempt to pending with bounded backoff."""
        policy = policy or DEFAULT_POLICY
        delay_seconds = policy.backoff_seconds(job.job_attempt or 1)
        job.status = "pending"
        job.failure_kind = failure_kind
        job.terminal_failure = False
        job.available_at = now + timedelta(seconds=delay_seconds)
        job.error_message = message
        job.completed_at = None
        self._clear_lease(job)
        self._db.flush()

    def _dead_letter(
        self,
        job: IngestionJob,
        message: str,
        *,
        failure_kind: str,
        now: datetime,
    ) -> None:
        """Move a permanent or exhausted generation out of automatic claims."""
        job.status = "dead_letter"
        job.failure_kind = failure_kind
        job.terminal_failure = True
        job.error_message = message
        job.completed_at = now
        self._clear_lease(job)
        self._db.flush()

    @staticmethod
    def _clear_lease(job: IngestionJob) -> None:
        """Clear ownership fields whenever an attempt stops running."""
        job.lease_owner = None
        job.lease_token = None
        job.lease_expires_at = None
        job.heartbeat_at = None

    def _record_persistent_failure(
        self,
        job: IngestionJob,
        *,
        envelope: FailureEnvelope,
        attempt: int,
        lease: AttemptLease | None = None,
        exc: Exception | None = None,
    ) -> None:
        """Persist one attempt's failure envelope on a session that outlives its rollback.

        A remap that failed inside its scientific savepoint keeps the failed action the
        handler recorded after that savepoint rolled back, so it is not rolled back here.
        """
        job_id = job.id
        rollback = getattr(self._db, "rollback", None)
        get = getattr(self._db, "get", None)
        if not callable(rollback) or not callable(get):
            self._record_failure(job, envelope)
            return
        single_attempt = single_attempt_job(job)
        failed_action = exc.action if single_attempt and isinstance(exc, RemapMetricError) else None
        if failed_action is None:
            rollback()
        if single_attempt:
            envelope = replace(
                envelope,
                code=REMAP_FAILED_CODE,
                message=safe_failure_message(REMAP_FAILED_CODE, {}),
            )
        if lease is not None:
            job.job_attempt = attempt
            if failed_action is not None:
                self._store_curation_action_id(job, failed_action)
            elif single_attempt:
                log_event(
                    self._db,
                    ctx=AuditContext.from_worker(job.actor, job_id=job.id),
                    action=AuditAction.UPDATE,
                    target_type=TargetType.INGESTION_JOB,
                    target_id=str(job.id),
                    workspace_id=UUID(job.step_details["worker"]["workspace_id"]),
                    after=envelope.as_error_detail(),
                    idempotency_key=f"{job.id}:{attempt}:failed",
                )
            # Before the fenced write, so a lost lease discards the failure and the
            # upload write with everything else this attempt would have published.
            self._record_failure(job, envelope)
            try:
                self._write_attempt_state(
                    self._db, job, lease, actor=IngestionActor.WORKER
                )
            except LeaseLostError:
                # Without this the successor's fence is the only thing logged and
                # the failure it replaced is never reported anywhere.
                logger.error(
                    "Ingestion job %s was reclaimed before this attempt could record "
                    "%s: %s",
                    job_id,
                    envelope.error_type,
                    envelope.internal_message,
                )
                raise
            self._commit()
            return
        persistent_job = get(IngestionJob, job_id)
        if persistent_job is None:
            logger.error(
                "Cannot persist failure for ingestion job %s after rollback; row missing",
                job_id,
            )
            return
        persistent_job.job_attempt = attempt
        self._record_failure(persistent_job, envelope)
        self._commit()

    def _record_upload_failure(
        self,
        job: IngestionJob,
        *,
        code: str,
        context: Mapping[str, object],
        terminal: bool,
    ) -> None:
        """Record why an attempt failed on the upload, and demote it when it is over.

        `terminal` is whether the job is dead-lettering. An upload the queue still
        holds a `pending` job for stays `processing`, because `failed` there tells
        the uploader the work is over while the next attempt is still to come.

        Only a `processing` upload is written. An upload that already reads
        `completed` belongs to a prior canonical generation, which the
        empty-replacement rule of `docs/contracts/ingestion-worker.md` requires a
        failed reprocess to leave exactly as it was. A later attempt that curates
        rows clears the cause and restores a demoted upload, through
        `restore_demoted_ingestion_artifacts` and `_publish_terminal_result`.

        The cause written here comes from the failure code, never from the
        exception: a duplicate upload of a failed file returns it as a warning,
        and exception text carries server paths, SQL and bound parameters (#650).
        """
        get = getattr(self._db, "get", None)
        if not callable(get):
            return
        data_source = get(DataSource, job.data_source_id)
        if data_source is None or data_source.uploaded_file_id is None:
            return
        uploaded_file = get(UploadedFile, data_source.uploaded_file_id)
        if uploaded_file is None:
            logger.error(
                "Ingestion job %s references uploaded file %s, which no longer "
                "exists; the upload stays in processing",
                job.id,
                data_source.uploaded_file_id,
            )
            return
        if uploaded_file.status != "processing":
            return
        if terminal:
            uploaded_file.status = "failed"
        uploaded_file.upload_metadata = {
            **(uploaded_file.upload_metadata or {}),
            "ingestion_error": safe_failure_message(code, context),
            "ingestion_error_code": code,
        }
