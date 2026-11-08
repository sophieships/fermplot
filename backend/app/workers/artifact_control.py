"""Token-fenced claims and fenced publication of durable artifact materialization.

Every control write names the attempt token, so a superseded or forged owner matches
zero rows. Publication is one short transaction that reauthorizes the initiating
credential, requires the head the request observed to still be the current head, and
re-fences the frozen input vector before a single row is inserted.

A claim occupies one slot of the shared interactive preparation pool, charged to the
principal that asked for the work, so materialization and interactive queries contend for
the same allowance instead of adding a private ceiling beside it.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import monotonic
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import Connection, Engine, func, select
from sqlalchemy.orm import Session
from pydantic import TypeAdapter

from app.core.attempt_policies import FAMILY_POLICIES, decide
from app.core.clock import database_now, utc_now
from app.core.authorization import (
    assert_deferred_credential_current,
    assert_live_workspace_authority,
)
from app.db.transaction_budget import transaction_budget
from app.models.domain import (
    Artifact,
    ArtifactMaterializationAttempt,
    ArtifactMaterializationRequest,
    ArtifactVersion,
    AuditAction,
    ScientificPreparationAdmission,
    TargetType,
)
from app.schemas.artifacts import ArtifactSpec
from app.schemas.auth import Principal
from app.services import artifacts as artifact_service
from app.services.artifact_kinds import PreparedArtifact
from app.services.attempt_state import LEASE_EXPIRED, lapse, live
from app.services.audit import log_event, stage_required_audit
from app.services.command_receipts import CommandContext, CommandRequest
from app.services.scientific_admission import (
    AdmissionRefused,
    admit_preparation,
    finish_admission,
)
from app.services.audit_context import AuditContext
from app.services.initiating_authority import (
    INITIATING_AUTHORITY_FIELDS,
    restore_initiating_authority,
)
from app.workers.attempt_updates import (
    bound_control_session,
    clear_attempt_backend,
    close_attempt,
    lock_unreleased_attempt,
    register_attempt_backend,
    update_unfinished_attempt,
)
from app.workers.process_identity import HostIdentity
from app.workers.response_control import (
    AttemptRefused,
    stop_registered_backend,
)

_POLICY = FAMILY_POLICIES["artifact"]
PUBLICATION_BUDGET_MS = 60_000
PUBLISHED = "published"
BACKEND_APPLICATION_PREFIX = "fermplot-artifact-science"
TRANSIENT_FAILURES = frozenset(
    {"supervisor_lost", "lease_expired", "worker_stopped", "busy_contention"}
)
_SPECS = TypeAdapter(ArtifactSpec)


@dataclass(frozen=True)
class ArtifactClaim:
    """Immutable identity of one claimed materialization attempt."""

    request_id: UUID
    attempt_id: UUID
    attempt_number: int
    token: UUID
    workspace_id: UUID
    artifact_id: UUID
    target_version_id: UUID
    expected_head_materialization_id: UUID | None
    kind: str
    admission_id: UUID
    intent: dict = field(repr=False)
    sql_deadline_at: datetime = field(default_factory=utc_now)
    wall_deadline_at: datetime = field(default_factory=utc_now)

    @property
    def spec(self) -> ArtifactSpec:
        """Return the exact definition this request recorded at admission."""
        return _SPECS.validate_python(self.intent["spec"])


def claim_next_request(
    db: Session,
    *,
    host: HostIdentity,
    supervisor_pid: int,
    supervisor_start_ticks: int,
    lease_seconds: int = _POLICY.lease_seconds,
    sql_deadline_seconds: int = _POLICY.sql_deadline_seconds,
    wall_deadline_seconds: int = _POLICY.wall_deadline_seconds,
) -> ArtifactClaim | None:
    """Claim the oldest queued request whose principal still has a shared slot, and commit it.

    The deadlines are absolute from the claim and are never renewed. A cancelled request is
    never claimed. The slot comes from the shared interactive preparation pool and is
    charged to the request's own principal; a workspace or principal already at its
    allowance leaves its requests queued rather than starting another process.
    """
    bound_control_session(db)
    workspaces = (
        db.execute(
            select(ArtifactMaterializationRequest.workspace_id)
            .where(
                ArtifactMaterializationRequest.state == "queued",
                ArtifactMaterializationRequest.cancel_requested_at.is_(None),
            )
            .group_by(ArtifactMaterializationRequest.workspace_id)
            .order_by(func.min(ArtifactMaterializationRequest.created_at))
        )
        .scalars()
        .all()
    )
    for workspace_id in workspaces:
        claimed = _admit_next_request(db, workspace_id, wall_deadline_seconds)
        if claimed is None:
            continue
        request, admission = claimed
        moment = admission.admitted_at
        attempt = ArtifactMaterializationAttempt(
            id=uuid4(),
            workspace_id=workspace_id,
            request_id=request.id,
            admission_id=admission.id,
            attempt_number=request.attempt_count + 1,
            token=uuid4(),
            service_instance_id=host.service_instance_id,
            host_boot_id=host.boot_id,
            pid_namespace_inode=host.pid_namespace_inode,
            supervisor_pid=supervisor_pid,
            supervisor_start_ticks=supervisor_start_ticks,
            claimed_at=moment,
            sql_deadline_at=moment + timedelta(seconds=sql_deadline_seconds),
            wall_deadline_at=moment + timedelta(seconds=wall_deadline_seconds),
            lease_expires_at=moment + timedelta(seconds=lease_seconds),
            heartbeat_at=moment,
        )
        db.add(attempt)
        request.state = "running"
        request.attempt_count += 1
        request.control_revision += 1
        claim = ArtifactClaim(
            request_id=request.id,
            attempt_id=attempt.id,
            attempt_number=attempt.attempt_number,
            token=attempt.token,
            workspace_id=workspace_id,
            artifact_id=request.artifact_id,
            target_version_id=request.target_version_id,
            expected_head_materialization_id=request.expected_head_materialization_id,
            kind=request.kind,
            intent=dict(request.intent),
            admission_id=admission.id,
            sql_deadline_at=attempt.sql_deadline_at,
            wall_deadline_at=attempt.wall_deadline_at,
        )
        db.commit()
        return claim
    db.rollback()
    return None


def _admit_next_request(
    db: Session, workspace_id: UUID, ttl_seconds: int
) -> tuple[ArtifactMaterializationRequest, ScientificPreparationAdmission] | None:
    """Admit the workspace's oldest claimable request whose principal still has a slot.

    A principal-scoped refusal passes over that principal's requests only; a
    workspace-scoped one leaves every request in the workspace queued.
    """
    refused: set[UUID] = set()
    while True:
        request = db.execute(
            select(ArtifactMaterializationRequest)
            .where(
                ArtifactMaterializationRequest.workspace_id == workspace_id,
                ArtifactMaterializationRequest.state == "queued",
                ArtifactMaterializationRequest.cancel_requested_at.is_(None),
                ArtifactMaterializationRequest.attempt_count < _POLICY.max_attempts,
                ArtifactMaterializationRequest.principal_id.not_in(refused),
            )
            .order_by(
                ArtifactMaterializationRequest.created_at, ArtifactMaterializationRequest.id
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if request is None:
            return None
        principal_id = request.principal_id
        try:
            admission = admit_preparation(
                db,
                workspace_id=workspace_id,
                principal_id=principal_id,
                ttl_seconds=ttl_seconds,
            )
        except AdmissionRefused as refusal:
            db.rollback()
            bound_control_session(db)
            if refusal.detail.get("scope") != "principal":
                return None
            refused.add(principal_id)
            continue
        return request, admission


def record_child_identity(
    db: Session, claim: ArtifactClaim, *, child_pid: int, child_start_ticks: int
) -> bool:
    """Persist the verified child identity before the child is allowed to start work."""
    bound_control_session(db)
    matched = update_unfinished_attempt(
        db,
        ArtifactMaterializationAttempt,
        claim.attempt_id,
        claim.token,
        {"child_pid": child_pid, "child_start_ticks": child_start_ticks},
    )
    db.commit()
    return matched


def heartbeat_attempt(
    db: Session, claim: ArtifactClaim, *, lease_seconds: int = _POLICY.lease_seconds
) -> bool:
    """Renew an unexpired lease from database wall time; false means it is gone or lapsed."""
    bound_control_session(db)
    # UPDATE can evaluate its clock predicate before waiting for an unchanged locked row.
    # Acquire that lock first so the renewal predicate observes time after the wait.
    db.execute(
        select(ArtifactMaterializationAttempt.id)
        .where(
            ArtifactMaterializationAttempt.id == claim.attempt_id,
            ArtifactMaterializationAttempt.token == claim.token,
        )
        .with_for_update()
    ).scalar_one_or_none()
    matched = update_unfinished_attempt(
        db,
        ArtifactMaterializationAttempt,
        claim.attempt_id,
        claim.token,
        {
            "heartbeat_at": func.clock_timestamp(),
            "lease_expires_at": func.clock_timestamp() + timedelta(seconds=lease_seconds),
        },
        live(ArtifactMaterializationAttempt),
    )
    db.commit()
    return matched


def attempt_refused(db: Session, claim: ArtifactClaim) -> str | None:
    """Return the closed reason this attempt may not continue, or None while it may."""
    row = db.execute(
        select(ArtifactMaterializationRequest.cancel_requested_at, ArtifactMaterializationAttempt)
        .join(
            ArtifactMaterializationAttempt,
            ArtifactMaterializationAttempt.request_id == ArtifactMaterializationRequest.id,
        )
        .where(
            ArtifactMaterializationAttempt.id == claim.attempt_id,
            ArtifactMaterializationAttempt.token == claim.token,
            ArtifactMaterializationAttempt.finished_at.is_(None),
        )
    ).one_or_none()
    if row is None:
        # No live attempt carries this token, so this owner was superseded or already
        # finished; that is a lost lease, not the caller cancelling.
        return LEASE_EXPIRED
    cancelled, attempt = row
    if cancelled is not None:
        return "cancelled"
    return lapse(attempt, database_now(db))


def attempt_lapse(db: Session, claim: ArtifactClaim) -> str | None:
    """Return the bound this attempt ran out of first at database time, or None."""
    attempt = db.execute(
        select(ArtifactMaterializationAttempt).where(
            ArtifactMaterializationAttempt.id == claim.attempt_id,
            ArtifactMaterializationAttempt.token == claim.token,
        )
    ).scalar_one_or_none()
    return None if attempt is None else lapse(attempt, database_now(db))


class ArtifactAttemptGuard:
    """The fence preparation checks; its deadlines are the original ones, never renewed."""

    def __init__(
        self,
        control: Engine,
        claim: ArtifactClaim,
        *,
        stop: threading.Event,
        wall_deadline_monotonic: float,
    ) -> None:
        self._control = control
        self.claim = claim
        self._stop = stop
        self._deadline = wall_deadline_monotonic

    def check_active(self) -> None:
        """Raise on a stop request, a cancellation or the original absolute deadline.

        Raises:
            AttemptRefused: The attempt may not continue.
        """
        if self._stop.is_set():
            raise AttemptRefused("worker_stopped")
        if monotonic() > self._deadline:
            raise AttemptRefused("deadline_exceeded")
        with Session(self._control) as db:
            reason = attempt_refused(db, self.claim)
        if reason is not None:
            raise AttemptRefused(reason)

    def register_backend(self, connection: Connection) -> None:
        """Name the scientific connection and record its PID and start time.

        Recording it is what lets a supervisor or the watchdog end this preparation's
        database work by exact identity, and what makes the attempt's occupancy provable
        rather than assumed.

        Raises:
            AttemptRefused: The attempt was cancelled or superseded while registering.
        """
        if not register_attempt_backend(
            self._control,
            connection,
            ArtifactMaterializationAttempt,
            self.claim.attempt_id,
            self.claim.token,
            f"{BACKEND_APPLICATION_PREFIX}:{self.claim.attempt_id}",
        ):
            raise AttemptRefused("lease_expired")
        self.check_active()

    def clear_backend(self) -> None:
        """Forget the backend identity after its snapshot connection has closed."""
        clear_attempt_backend(
            self._control, ArtifactMaterializationAttempt, self.claim.attempt_id, self.claim.token
        )


def stop_artifact_backend(db: Session, attempt_id: UUID, token: UUID, *, terminate: bool) -> bool:
    """Cancel or terminate this attempt's registered science backend; true means proven absent.

    The row is reread here so the decision uses the backend triple as it stands now, not
    one an earlier pass cached.
    """
    attempt = db.execute(
        select(ArtifactMaterializationAttempt).where(
            ArtifactMaterializationAttempt.id == attempt_id,
            ArtifactMaterializationAttempt.token == token,
        )
    ).scalar_one_or_none()
    if attempt is None:
        return True
    return stop_registered_backend(db, attempt, terminate=terminate)


def restore_actor(db: Session, claim: ArtifactClaim) -> Principal:
    """Reconstruct the initiating identity; the caller must authorize it next."""
    row = db.execute(
        select(
            *(getattr(ArtifactMaterializationRequest, name) for name in INITIATING_AUTHORITY_FIELDS)
        ).where(ArtifactMaterializationRequest.id == claim.request_id)
    ).one()
    return restore_initiating_authority(
        db, workspace_id=claim.workspace_id, fields=dict(zip(INITIATING_AUTHORITY_FIELDS, row))
    )


def reauthorize(db: Session, claim: ArtifactClaim) -> Principal:
    """Reconstruct and then actually authorize the initiating identity.

    Raises:
        AttemptRefused: The credential or the workspace role no longer covers the work.
    """
    actor = restore_actor(db, claim)
    try:
        assert_live_workspace_authority(db, actor, "technician")
        assert_deferred_credential_current(db, actor)
    except HTTPException as exc:
        raise AttemptRefused("authorization_revoked") from exc
    return actor


def publish_materialization(
    db: Session, claim: ArtifactClaim, prepared: PreparedArtifact
) -> UUID:
    """Install the prepared evidence under the exact request, version and head fences.

    Returns the published materialization identity.

    Raises:
        AttemptRefused: Cancellation, a revoked credential, a head that moved on, a
            changed input vector or a crossed wall deadline. Nothing is published.
    """
    with transaction_budget(
        db.connection(), timeout_ms=PUBLICATION_BUDGET_MS, lock_timeout_ms=2_000
    ):
        request = db.execute(
            select(ArtifactMaterializationRequest)
            .where(
                ArtifactMaterializationRequest.id == claim.request_id,
                ArtifactMaterializationRequest.state == "running",
                ArtifactMaterializationRequest.finished_at.is_(None),
            )
            .with_for_update()
        ).scalar_one_or_none()
        if request is None or request.cancel_requested_at is not None:
            raise AttemptRefused("cancelled")
        attempt = db.execute(
            select(ArtifactMaterializationAttempt)
            .where(
                ArtifactMaterializationAttempt.id == claim.attempt_id,
                ArtifactMaterializationAttempt.token == claim.token,
                ArtifactMaterializationAttempt.finished_at.is_(None),
            )
            .with_for_update()
        ).scalar_one_or_none()
        if attempt is None:
            raise AttemptRefused(LEASE_EXPIRED)
        lapsed = lapse(attempt, database_now(db))
        if lapsed is not None:
            raise AttemptRefused(lapsed)
        actor = reauthorize(db, claim)
        artifact = db.execute(
            select(Artifact)
            .where(
                Artifact.id == claim.artifact_id, Artifact.workspace_id == claim.workspace_id
            )
            .with_for_update()
        ).scalar_one_or_none()
        if artifact is None or artifact.state != "active":
            raise AttemptRefused("artifact_unavailable")
        if artifact.head_materialization_id != request.expected_head_materialization_id:
            raise AttemptRefused("head_advanced")
        version = db.get(ArtifactVersion, claim.target_version_id)
        if version is None or version.artifact_id != artifact.id:
            raise AttemptRefused("artifact_unavailable")
        context = _publication_context(claim, actor, request)
        try:
            artifact_service.fence_input_vector(db, claim.workspace_id, prepared)
        except artifact_service.InputsChanged as exc:
            raise AttemptRefused("inputs_changed") from exc
        materialization = artifact_service.insert_materialization(
            db, context, artifact.id, version, prepared
        )
        db.flush()
        artifact.head_version_id = version.id
        artifact.head_materialization_id = materialization.id
        artifact.title = version.title
        artifact.record_revision += 1
        request.state = "succeeded"
        request.materialization_id = materialization.id
        request.finished_at = utc_now()
        request.control_revision += 1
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
            idempotency_key=str(claim.attempt_id),
            strict=True,
        )
        db.flush()
        lapsed = lapse(attempt, database_now(db))
        if lapsed is not None:
            raise AttemptRefused(lapsed)
        try:
            assert_deferred_credential_current(db, actor)
        except HTTPException as exc:
            raise AttemptRefused("authorization_revoked") from exc
        published = materialization.id
        db.commit()
    return published


def _publication_context(
    claim: ArtifactClaim, actor: Principal, request: ArtifactMaterializationRequest
) -> CommandContext:
    """Build the command context the shared insertion helpers publish evidence under."""
    return CommandContext(
        receipt_id=request.receipt_id,
        workspace_id=claim.workspace_id,
        actor=actor,
        audit=AuditContext(actor_name=actor.display_name, source="system"),
        request=CommandRequest(
            operation="artifacts.materialize",
            idempotency_key=str(claim.attempt_id),
            path={"request_id": str(claim.request_id)},
            body={},
        ),
    )


def finalize_attempt(
    db: Session,
    *,
    request_id: UUID,
    attempt_id: UUID,
    token: UUID,
    code: str,
    exit_confirmed: bool,
    backend_confirmed: bool,
    actor_name: str,
) -> str | None:
    """Close one attempt and, when its containment is proven, release its slot.

    Rows are locked request-then-attempt, the order publication takes them. The terminal
    code fails the request when no attempt remains, and returns it to ``queued`` only for
    a transient failure that still has attempts left *and* whose containment this call
    proved: a requeue while an unconfirmed child may still hold a science backend would
    let a replacement attempt run beside it. Because releasing is the only route back to
    ``queued`` and a released attempt matches nothing here, a later pass over a superseded
    attempt cannot reach the transition at all. Returns the request state the row now
    carries, or None when a stale owner matched nothing.
    """
    moment = utc_now()
    bound_control_session(db)
    request = db.execute(
        select(ArtifactMaterializationRequest)
        .where(ArtifactMaterializationRequest.id == request_id)
        .with_for_update()
    ).scalar_one()
    attempt = lock_unreleased_attempt(
        db,
        ArtifactMaterializationAttempt,
        attempt_id,
        token,
        ArtifactMaterializationAttempt.request_id == request_id,
    )
    if attempt is None:
        return None
    code, released = close_attempt(
        attempt, code, moment, exit_confirmed=exit_confirmed, backend_confirmed=backend_confirmed
    )
    if released:
        finish_admission(db, attempt.admission_id)
    db.flush()
    # A published attempt finished its request inside the publication transaction, so
    # only an unpublished outcome reaches an unfinished request here.
    if request.finished_at is not None:
        return request.state
    before = {"state": request.state, "attempt_count": request.attempt_count}
    if request.cancel_requested_at is not None:
        request.state = "cancelled"
        request.finished_at = moment
    elif decide(_POLICY, request.attempt_count, retryable=code in TRANSIENT_FAILURES) is not None:
        if not released:
            return request.state
        request.state = "queued"
    else:
        request.state = "failed"
        request.failure_code = code
        request.finished_at = moment
    request.control_revision += 1
    db.flush()
    stage_required_audit(
        db,
        ctx=AuditContext.from_worker(actor_name, job_id=request.id),
        action=AuditAction.UPDATE,
        target_type=TargetType.ARTIFACT_REQUEST,
        target_id=str(request.id),
        before=before,
        after={
            "state": request.state,
            "attempt_count": request.attempt_count,
            "attempt_outcome": code,
            "failure_code": request.failure_code,
            "control_revision": str(request.control_revision),
        },
        workspace_id=request.workspace_id,
    )
    return request.state
