"""Artifact materialization as a job kind: its body, its publication and its slot hooks.

The body reads in a scientific snapshot and registers its backend on the job so the
reaper can end it. Publication is one short transaction that locks the claimed job,
reauthorizes the initiating credential, requires the head the request observed to still
be the current head, re-fences the frozen input vector and ends the job ``succeeded``
with the evidence it inserts.

A claim occupies one slot of the shared interactive preparation pool, charged to the
principal that asked for the work, so materialization and interactive queries contend for
the same allowance instead of adding a private ceiling beside it.
"""

from __future__ import annotations

import logging
import threading
from time import monotonic
from uuid import UUID

from fastapi import HTTPException
from pydantic import TypeAdapter
from sqlalchemy import Connection, Engine, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES
from app.core.authorization import (
    assert_deferred_credential_current,
    assert_live_workspace_authority,
)
from app.core.job_status import JobRefusal, JobState
from app.db.database import DATABASE_URL, ScientificReadUnavailable, scientific_read_session
from app.db.transaction_budget import transaction_budget
from app.kernel.database_waits import is_bounded_wait_error
from app.kernel.refusals import Refusal
from app.models.domain import (
    Artifact,
    ArtifactMaterializationRequest,
    ArtifactVersion,
    AuditAction,
    Job,
    TargetType,
)
from app.schemas.artifacts import ArtifactSpec
from app.schemas.auth import Principal
from app.services import artifacts as artifact_service
from app.services.artifact_kinds import prepare_artifact, render_artifact
from app.services.artifact_preparation import PreparedArtifact
from app.services.artifact_requests import MATERIALIZATION_KIND, public_revision
from app.services.audit import log_event, stage_required_audit
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.command_transactions import CommandBusyError
from app.services.experiment_refusals import ExperimentRefused
from app.services.initiating_authority import initiating_actor
from app.services.scientific_admission import admit_job, release_job
from app.services.scientific_queries import QueryRefused
from app.workers import job_backends, job_queue
from app.workers.attempt_updates import control_engine
from app.workers.job_backends import SQL_DEADLINE_EXCEEDED
from app.workers.job_kinds import JobKind, register_kind
from app.workers.job_queue import JobClaim, JobRefused, transact

logger = logging.getLogger(__name__)
_POLICY = FAMILY_POLICIES["artifact"]
PUBLICATION_BUDGET_MS = 60_000
BACKEND_APPLICATION_PREFIX = "fermplot-artifact-science"
TRANSIENT_FAILURES = frozenset({"worker_stopped", "busy_contention"})
WORKER_ACTOR = "job-worker"
_SPECS = TypeAdapter(ArtifactSpec)


def _request(db: Session, claim: JobClaim, *, lock: bool = False) -> ArtifactMaterializationRequest:
    statement = select(ArtifactMaterializationRequest).where(
        ArtifactMaterializationRequest.id == claim.job_id
    )
    return db.execute(statement.with_for_update() if lock else statement).scalar_one()


def reauthorize(db: Session, job: Job) -> Principal:
    """Reconstruct and then actually authorize the identity that asked for ``job``.

    Raises:
        JobRefused: The credential or the workspace role no longer covers the work.
    """
    actor = initiating_actor(db, job)
    try:
        assert_live_workspace_authority(db, actor, "technician")
        assert_deferred_credential_current(db, actor)
    except HTTPException as exc:
        raise JobRefused("authority_revoked") from exc
    return actor


class _Fence:
    """What preparation checks between its steps; the deadline is the claim's own."""

    def __init__(
        self,
        control: Engine,
        claim: JobClaim,
        *,
        stop: threading.Event,
        wall_deadline_monotonic: float,
    ) -> None:
        self._control = control
        self._claim = claim
        self._stop = stop
        self._deadline = wall_deadline_monotonic

    def check_active(self) -> None:
        """Raise on a stop request, the wall deadline, a cancellation or a lost lease.

        Raises:
            JobRefused: The claim may not continue.
        """
        if self._stop.is_set():
            raise JobRefused("worker_stopped")
        if monotonic() > self._deadline:
            raise JobRefused(JobRefusal.DEADLINE_EXCEEDED)
        refusal = transact(self._control, lambda db: job_queue.heartbeat(db, self._claim))
        if refusal is not None:
            raise JobRefused(refusal)

    def register_backend(self, connection: Connection) -> None:
        """Name the scientific connection and record it on the job, so the reaper can end it.

        Raises:
            JobRefused: The claim was cancelled or superseded while registering.
        """
        name = f"{BACKEND_APPLICATION_PREFIX}:{self._claim.token}"
        if not transact(
            self._control,
            lambda db: job_backends.register_backend(db, self._claim, connection, name),
        ):
            raise JobRefused(JobRefusal.LEASE_LOST)
        self.check_active()

    def clear_backend(self) -> None:
        """Forget the backend once its snapshot connection has closed."""
        transact(self._control, lambda db: job_backends.clear_backend(db, self._claim))

    def ended_at_sql_deadline(self, exc: DBAPIError) -> bool:
        """Say whether ``exc`` from the registered snapshot ended it past the SQL deadline."""
        return job_backends.ended_at_sql_deadline(self._control, self._claim, exc)


def publish_materialization(db: Session, claim: JobClaim, prepared: PreparedArtifact) -> UUID:
    """Install the prepared evidence under the job, request, version and head fences.

    Returns the published materialization identity.

    Raises:
        JobRefused: Cancellation, a lost or lapsed lease, a revoked credential, a head
            that moved on or a changed input vector. Nothing is published.
    """
    with transaction_budget(
        db.connection(), timeout_ms=PUBLICATION_BUDGET_MS, lock_timeout_ms=2_000
    ):
        job = job_queue.publishable(db, claim)
        if job.receipt_id is None:
            raise JobRefused("internal_error")
        request = _request(db, claim, lock=True)
        actor = reauthorize(db, job)
        artifact = db.execute(
            select(Artifact)
            .where(Artifact.id == request.artifact_id, Artifact.workspace_id == claim.workspace_id)
            .with_for_update()
        ).scalar_one_or_none()
        if artifact is None or artifact.state != "active":
            raise JobRefused("artifact_unavailable")
        if artifact.head_materialization_id != request.expected_head_materialization_id:
            raise JobRefused("head_advanced")
        version = db.get(ArtifactVersion, request.target_version_id)
        if version is None or version.artifact_id != artifact.id:
            raise JobRefused("artifact_unavailable")
        context = CommandContext(
            receipt_id=job.receipt_id,
            workspace_id=claim.workspace_id,
            actor=actor,
            audit=AuditContext.from_job(actor, job),
            request=CommandRequest(
                operation="artifacts.materialize",
                idempotency_key=str(claim.token),
                path={"request_id": str(request.id)},
                body={},
            ),
        )
        try:
            artifact_service.fence_input_vector(db, claim.workspace_id, prepared)
        except artifact_service.InputsChanged as exc:
            raise JobRefused("inputs_changed") from exc
        materialization = artifact_service.insert_materialization(
            db, context, artifact.id, version, prepared
        )
        db.flush()
        artifact.head_version_id = version.id
        artifact.head_materialization_id = materialization.id
        artifact.title = version.title
        artifact.record_revision += 1
        request.materialization_id = materialization.id
        log_event(
            db,
            ctx=context.audit,
            action=AuditAction.UPDATE,
            target_type=TargetType.ARTIFACT_REQUEST,
            target_id=str(request.id),
            after={
                "state": "succeeded",
                "artifact_id": str(artifact.id),
                "version_id": str(version.id),
                "materialization_id": str(materialization.id),
                "payload_hash": materialization.payload_hash,
            },
            workspace_id=claim.workspace_id,
            idempotency_key=str(claim.token),
            strict=True,
        )
        db.flush()
        job_queue.finish(db, claim, JobState.SUCCEEDED)
        try:
            assert_deferred_credential_current(db, actor)
        except HTTPException as exc:
            raise JobRefused("authority_revoked") from exc
        published = materialization.id
        db.commit()
    return published


def _materialize(
    claim: JobClaim, database_url: str, stop: threading.Event, wall_deadline_monotonic: float
) -> None:
    if monotonic() >= wall_deadline_monotonic:
        raise JobRefused(JobRefusal.DEADLINE_EXCEEDED)
    control = control_engine(database_url, f"fermplot-artifact-control:{claim.token}")
    science = control_engine(database_url, f"fermplot-artifact:{claim.token}")
    fence = _Fence(control, claim, stop=stop, wall_deadline_monotonic=wall_deadline_monotonic)
    try:
        with Session(control) as db:
            actor = reauthorize(db, db.get_one(Job, claim.job_id))
            spec = _SPECS.validate_python(_request(db, claim).intent["spec"])
        fence.check_active()
        try:
            with scientific_read_session(science) as snapshot:
                fence.register_backend(snapshot.connection())
                try:
                    loaded = prepare_artifact(snapshot, actor, spec)
                except DBAPIError as exc:
                    if fence.ended_at_sql_deadline(exc):
                        raise JobRefused(SQL_DEADLINE_EXCEEDED) from exc
                    raise
        finally:
            fence.clear_backend()
        prepared = render_artifact(loaded)
        fence.check_active()
        with Session(control) as db:
            publish_materialization(db, claim, prepared)
    finally:
        science.dispose()
        control.dispose()


def run_attempt(
    claim: JobClaim,
    *,
    stop: threading.Event,
    wall_deadline_monotonic: float,
    database_url: str = DATABASE_URL,
) -> None:
    """Prepare and publish one claimed materialization.

    The credential is authorized before preparation and again inside the publication
    transaction.

    Raises:
        JobRefused: Nothing was published; ``code`` is the closed failure.
    """
    try:
        _materialize(claim, database_url, stop, wall_deadline_monotonic)
    except JobRefused:
        raise
    except (ScientificReadUnavailable, CommandBusyError) as exc:
        raise JobRefused("busy_contention") from exc
    except QueryRefused as exc:
        raise JobRefused("scientific_query_refused") from exc
    except ExperimentRefused as refused:
        raise JobRefused(refused.code) from refused
    except (Refusal, HTTPException) as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        raise JobRefused(str(detail.get("code", "preparation_refused"))) from exc
    except DBAPIError as exc:
        code = "busy_contention" if is_bounded_wait_error(exc) else "internal_error"
        raise JobRefused(code) from exc
    except Exception as exc:
        logger.exception("Materialization job %s failed", claim.job_id)
        raise JobRefused("internal_error") from exc


def _admit(db: Session, job: Job) -> bool:
    return admit_job(db, job, ttl_seconds=ARTIFACT_KIND.wall_deadline_seconds)


def _settled(db: Session, job: Job, code: str) -> None:
    stage_required_audit(
        db,
        ctx=AuditContext.from_job(WORKER_ACTOR, job),
        action=AuditAction.UPDATE,
        target_type=TargetType.ARTIFACT_REQUEST,
        target_id=str(job.id),
        before={"state": JobState.RUNNING, "attempt_count": job.attempt_count},
        after={
            "state": job.state,
            "attempt_count": job.attempt_count,
            "attempt_outcome": code,
            "failure_code": job.error_code,
            "control_revision": str(public_revision(job)),
        },
        workspace_id=job.workspace_id,
    )


ARTIFACT_KIND = register_kind(
    JobKind(
        name=MATERIALIZATION_KIND,
        body=run_attempt,
        policy=_POLICY,
        retryable=TRANSIENT_FAILURES,
        admit=_admit,
        release=release_job,
        settled=_settled,
        poll_seconds=2.0,
        poll_setting="ARTIFACT_JOB_POLL_SECONDS",
    )
)
