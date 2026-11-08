"""Token-fenced claims of report exports and the fenced attachment of their bytes.

Every control write names the attempt token, so a superseded or forged owner matches
zero rows. The manifest is loaded only after the requester is reauthorized, no
transaction is open while the render child works, and attachment is one short
transaction that fences the token and the lease expiry again, reauthorizes again, stores
the exact bytes with their digest and commits the terminal state and its audit row.
A failed or stale attempt inserts no file.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.attempt_policies import FAMILY_POLICIES, decide
from app.core.authorization import (
    assert_deferred_credential_current,
    assert_live_workspace_authority,
)
from app.core.clock import database_now
from app.db.transaction_budget import TransactionBudgetExceeded, transaction_budget
from app.models.domain import (
    REPORT_EXPORT_FILE_MAX_BYTES,
    AuditAction,
    ReportExportAttempt,
    ReportExportFile,
    ReportExportRequest,
    ReportExportWorker,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.report_publication import PublicationManifest, manifest_digest
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.kernel.database_waits import is_bounded_wait_error
from app.services.initiating_authority import (
    INITIATING_AUTHORITY_FIELDS,
    restore_initiating_authority,
)
from app.services.publication_manifests import load_publication_manifest
from app.services.report_exports import MEDIA_TYPES, download_filename
from app.workers.attempt_updates import bound_control_session, lock_unreleased_attempt
from app.workers.process_identity import HostIdentity
from app.workers.response_control import AttemptRefused

_POLICY = FAMILY_POLICIES["export"]
ATTACHMENT_BUDGET_MS = 30_000
RENDERED = "rendered"
TRANSIENT_FAILURES = frozenset(
    {"lease_expired", "supervisor_lost", "worker_stopped", "busy_contention"}
)


@dataclass(frozen=True)
class ExportClaim:
    """Immutable identity of one claimed export attempt."""

    request_id: UUID
    attempt_id: UUID
    attempt_number: int
    token: UUID
    workspace_id: UUID
    publication_id: UUID
    manifest_hash: str
    format: str
    renderer_profile: str
    renderer_build: str
    wall_deadline_at: datetime



def register_worker(
    db: Session,
    *,
    service_instance_id: UUID,
    host: HostIdentity,
    pid: int,
    renderer_profile: str,
    renderer_build: str,
    sandbox: str,
) -> None:
    """Record a worker that proved its sandbox and isolation, and commit it."""
    moment = database_now(db)
    db.merge(
        ReportExportWorker(
            service_instance_id=service_instance_id,
            renderer_profile=renderer_profile,
            renderer_build=renderer_build,
            host_boot_id=host.boot_id,
            pid_namespace_inode=host.pid_namespace_inode,
            pid=pid,
            sandbox=sandbox,
            started_at=moment,
            heartbeat_at=moment,
        )
    )
    db.commit()


def heartbeat_worker(db: Session, service_instance_id: UUID) -> bool:
    """Renew the worker heartbeat; false means the registration is gone."""
    bound_control_session(db)
    matched = db.execute(
        update(ReportExportWorker)
        .where(ReportExportWorker.service_instance_id == service_instance_id)
        .values(heartbeat_at=func.clock_timestamp())
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    return matched == 1


def retire_worker(db: Session, service_instance_id: UUID) -> None:
    """Remove the worker registration so new commands are refused immediately."""
    db.execute(
        ReportExportWorker.__table__.delete().where(
            ReportExportWorker.service_instance_id == service_instance_id
        )
    )
    db.commit()


def expire_lost_attempts(db: Session) -> int:
    """Finish every attempt whose lease lapsed and requeue or fail its request.

    Only the control row changes: the attempt's exit is not proven here, so
    ``exit_confirmed_at`` and ``released_at`` stay empty for recovery. The lapsed owner's
    later attachment cannot match its token any more.
    """
    bound_control_session(db)
    lost = db.execute(
        select(ReportExportAttempt)
        .where(
            ReportExportAttempt.finished_at.is_(None),
            ReportExportAttempt.lease_expires_at < func.clock_timestamp(),
        )
        .with_for_update(skip_locked=True)
    ).scalars().all()
    moment = database_now(db)
    for attempt in lost:
        attempt.finished_at = moment
        attempt.terminal_reason = "lease_expired"
        request = db.execute(
            select(ReportExportRequest)
            .where(ReportExportRequest.id == attempt.request_id)
            .with_for_update()
        ).scalar_one()
        if request.finished_at is None:
            if decide(_POLICY, request.attempt_count) is not None:
                request.state = "queued"
            else:
                request.state = "failed"
                request.failure_code = "lease_expired"
                request.finished_at = database_now(db)
            request.control_revision += 1
    db.commit()
    return len(lost)


def claim_next_request(
    db: Session,
    *,
    host: HostIdentity,
    service_instance_id: UUID,
    supervisor_pid: int,
    supervisor_start_ticks: int,
    renderer_profile: str,
    renderer_build: str,
    lease_seconds: int = _POLICY.lease_seconds,
    wall_deadline_seconds: float = _POLICY.wall_deadline_seconds,
) -> ExportClaim | None:
    """Claim the oldest queued request of this worker's profile, and commit the claim.

    The wall deadline is absolute from the claim and never renewed. A request of another
    profile is never claimed, so a profile change cannot redirect it to this build.
    """
    bound_control_session(db)
    request = db.execute(
        select(ReportExportRequest)
        .where(
            ReportExportRequest.state == "queued",
            ReportExportRequest.renderer_profile == renderer_profile,
            ReportExportRequest.attempt_count < _POLICY.max_attempts,
        )
        .order_by(ReportExportRequest.created_at, ReportExportRequest.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).scalar_one_or_none()
    if request is None:
        db.rollback()
        return None
    moment = database_now(db)
    attempt = ReportExportAttempt(
        id=uuid4(),
        workspace_id=request.workspace_id,
        request_id=request.id,
        attempt_number=request.attempt_count + 1,
        token=uuid4(),
        renderer_build=renderer_build,
        service_instance_id=service_instance_id,
        host_boot_id=host.boot_id,
        pid_namespace_inode=host.pid_namespace_inode,
        supervisor_pid=supervisor_pid,
        supervisor_start_ticks=supervisor_start_ticks,
        claimed_at=moment,
        wall_deadline_at=moment + timedelta(seconds=wall_deadline_seconds),
        lease_expires_at=moment + timedelta(seconds=lease_seconds),
        heartbeat_at=moment,
    )
    db.add(attempt)
    request.state = "running"
    request.attempt_count += 1
    request.control_revision += 1
    claim = ExportClaim(
        request_id=request.id,
        attempt_id=attempt.id,
        attempt_number=attempt.attempt_number,
        token=attempt.token,
        workspace_id=request.workspace_id,
        publication_id=request.publication_id,
        manifest_hash=request.manifest_hash,
        format=request.format,
        renderer_profile=request.renderer_profile,
        renderer_build=renderer_build,
        wall_deadline_at=attempt.wall_deadline_at,
    )
    db.commit()
    return claim


def _fenced_attempt_update(
    db: Session, claim: ExportClaim, values: Callable[[datetime], dict]
) -> bool:
    attempt = db.execute(
        select(ReportExportAttempt)
        .where(
            ReportExportAttempt.id == claim.attempt_id,
            ReportExportAttempt.request_id == claim.request_id,
            ReportExportAttempt.token == claim.token,
            ReportExportAttempt.finished_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if attempt is None:
        return False
    moment = database_now(db)
    if attempt.lease_expires_at <= moment or attempt.wall_deadline_at <= moment:
        return False
    for name, value in values(moment).items():
        setattr(attempt, name, value)
    db.flush()
    return True


def record_child_identity(
    db: Session, claim: ExportClaim, *, child_pid: int, child_start_ticks: int
) -> bool:
    """Persist the verified render child identity before the child may start."""
    bound_control_session(db)
    matched = _fenced_attempt_update(
        db, claim, lambda _: {"child_pid": child_pid, "child_start_ticks": child_start_ticks}
    )
    db.commit()
    return matched


def heartbeat_attempt(
    db: Session, claim: ExportClaim, *, lease_seconds: int = _POLICY.lease_seconds
) -> bool:
    """Renew the lease of the exact attempt and token, or report that it is gone."""
    bound_control_session(db)
    matched = _fenced_attempt_update(
        db,
        claim,
        lambda moment: {
            "heartbeat_at": moment,
            "lease_expires_at": moment + timedelta(seconds=lease_seconds),
        },
    )
    db.commit()
    return matched


def attempt_refused(db: Session, claim: ExportClaim) -> str | None:
    """Return the closed reason this attempt may not continue, or None while it may."""
    row = db.execute(
        select(
            ReportExportRequest.finished_at,
            ReportExportAttempt.wall_deadline_at,
            ReportExportAttempt.lease_expires_at,
            func.clock_timestamp(),
        )
        .join(ReportExportAttempt, ReportExportAttempt.request_id == ReportExportRequest.id)
        .where(
            ReportExportAttempt.id == claim.attempt_id,
            ReportExportAttempt.request_id == claim.request_id,
            ReportExportAttempt.token == claim.token,
            ReportExportAttempt.finished_at.is_(None),
        )
    ).one_or_none()
    if row is None:
        return "lease_expired"
    finished, wall_deadline, lease_expiry, moment = row
    if finished is not None:
        return "superseded"
    if lease_expiry <= moment:
        return "lease_expired"
    if wall_deadline <= moment:
        return "deadline_exceeded"
    return None


def remaining_wall_seconds(db: Session, claim: ExportClaim) -> float:
    """Return the seconds left before the claim's wall deadline on the database clock."""
    return (claim.wall_deadline_at - database_now(db)).total_seconds()


def reauthorize(db: Session, claim: ExportClaim) -> Principal:
    """Reconstruct the requester and authorize it to read the workspace now.

    Raises:
        AttemptRefused: The credential or the membership no longer covers reading.
    """
    row = db.execute(
        select(*(getattr(ReportExportRequest, name) for name in INITIATING_AUTHORITY_FIELDS)).where(
            ReportExportRequest.id == claim.request_id
        )
    ).one()
    try:
        actor = restore_initiating_authority(
            db, workspace_id=claim.workspace_id, fields=dict(zip(INITIATING_AUTHORITY_FIELDS, row))
        )
        assert_live_workspace_authority(db, actor, "viewer")
        assert_deferred_credential_current(db, actor)
    except HTTPException as exc:
        raise AttemptRefused("authorization_revoked") from exc
    return actor


def load_manifest(db: Session, claim: ExportClaim) -> PublicationManifest:
    """Reauthorize, then return the frozen manifest the request pinned.

    Raises:
        AttemptRefused: Authority is gone, the publication is hidden, or its manifest no
            longer hashes to what the request observed, or a bounded database wait expired.
    """
    connection = db.connection()
    remaining_ms = int(remaining_wall_seconds(db, claim) * 1000)
    if remaining_ms <= 0:
        raise AttemptRefused("deadline_exceeded")
    try:
        with transaction_budget(
            connection, timeout_ms=remaining_ms, lock_timeout_ms=min(2_000, remaining_ms)
        ):
            reauthorize(db, claim)
            manifest = load_publication_manifest(db, claim.workspace_id, claim.publication_id)
            if manifest is None or manifest.workspace_id != claim.workspace_id:
                raise AttemptRefused("publication_unavailable")
            if manifest_digest(manifest) != claim.manifest_hash:
                raise AttemptRefused("publication_changed")
            if db.scalar(select(func.clock_timestamp())) >= claim.wall_deadline_at:
                raise AttemptRefused("deadline_exceeded")
            return manifest
    except (DBAPIError, TransactionBudgetExceeded) as exc:
        db.rollback()
        if isinstance(exc, TransactionBudgetExceeded) or is_bounded_wait_error(exc):
            raise AttemptRefused("busy_contention") from exc
        raise


def attach_output(
    db: Session,
    claim: ExportClaim,
    *,
    manifest: PublicationManifest,
    content: bytes,
    sha256: str,
    digests: dict[str, str],
) -> UUID:
    """Store the exact rendered bytes under the token, lease and authority fences.

    ``sha256`` is computed by the caller before this transaction opens. Returns the file
    identity.

    Raises:
        AttemptRefused: The bytes exceed the ceiling, the request or lease moved on, the
            requester lost authority or the wall deadline crossed. Nothing is stored.
    """
    if len(content) > REPORT_EXPORT_FILE_MAX_BYTES:
        raise AttemptRefused("output_too_large")
    try:
        with transaction_budget(
            db.connection(), timeout_ms=ATTACHMENT_BUDGET_MS, lock_timeout_ms=2_000
        ):
            actor = reauthorize(db, claim)
            current_manifest = load_publication_manifest(
                db, claim.workspace_id, claim.publication_id
            )
            if current_manifest is None or current_manifest.workspace_id != claim.workspace_id:
                raise AttemptRefused("publication_unavailable")
            if manifest_digest(current_manifest) != claim.manifest_hash:
                raise AttemptRefused("publication_changed")
            attempt = db.execute(
                select(ReportExportAttempt)
                .where(
                    ReportExportAttempt.id == claim.attempt_id,
                    ReportExportAttempt.request_id == claim.request_id,
                    ReportExportAttempt.token == claim.token,
                    ReportExportAttempt.finished_at.is_(None),
                    ReportExportAttempt.lease_expires_at > func.clock_timestamp(),
                )
                .with_for_update()
            ).scalar_one_or_none()
            if attempt is None:
                raise AttemptRefused("lease_expired")
            request = db.execute(
                select(ReportExportRequest)
                .where(
                    ReportExportRequest.id == claim.request_id,
                    ReportExportRequest.state == "running",
                    ReportExportRequest.finished_at.is_(None),
                )
                .with_for_update()
            ).scalar_one_or_none()
            if request is None:
                raise AttemptRefused("superseded")
            moment = database_now(db)
            file = ReportExportFile(
                id=uuid4(),
                workspace_id=claim.workspace_id,
                request_id=request.id,
                attempt_id=attempt.id,
                publication_id=claim.publication_id,
                manifest_hash=claim.manifest_hash,
                format=claim.format,
                renderer_profile=claim.renderer_profile,
                renderer_build=claim.renderer_build,
                media_type=MEDIA_TYPES[claim.format],
                filename=download_filename(manifest.title, claim.publication_id, claim.format),
                byte_length=len(content),
                sha256=sha256,
                content=content,
                digests=digests,
            )
            db.add(file)
            db.flush()
            request.state = "succeeded"
            request.output_id = file.id
            request.finished_at = moment
            request.control_revision += 1
            attempt.finished_at = moment
            attempt.terminal_reason = RENDERED
            log_event(
                db,
                ctx=AuditContext(actor_name=actor.display_name, source="system"),
                action=AuditAction.UPDATE,
                target_type=TargetType.REPORT_EXPORT,
                target_id=str(request.id),
                after={
                    "state": "succeeded",
                    "file_id": str(file.id),
                    "sha256": sha256,
                    "byte_length": len(content),
                    "renderer_build": claim.renderer_build,
                },
                workspace_id=claim.workspace_id,
                idempotency_key=str(claim.attempt_id),
                strict=True,
            )
            db.flush()
            if db.scalar(select(func.clock_timestamp() >= attempt.lease_expires_at)):
                raise AttemptRefused("lease_expired")
            if db.scalar(select(func.clock_timestamp() >= attempt.wall_deadline_at)):
                raise AttemptRefused("deadline_exceeded")
            stored = file.id
            try:
                assert_deferred_credential_current(db, actor)
            except HTTPException as exc:
                raise AttemptRefused("authorization_revoked") from exc
            db.commit()
    except BaseException:
        db.rollback()
        raise
    return stored


def finalize_attempt(
    db: Session,
    *,
    request_id: UUID,
    attempt_id: UUID,
    token: UUID,
    code: str,
    exit_confirmed: bool,
) -> str | None:
    """Close one attempt and record whether its render tree is proven gone.

    A transient code with attempts left returns the request to ``queued``; any other
    unpublished outcome fails it. Returns the request state, or None when a stale owner
    matched nothing.
    """
    bound_control_session(db)
    attempt = lock_unreleased_attempt(
        db, ReportExportAttempt, attempt_id, token, ReportExportAttempt.request_id == request_id
    )
    if attempt is None:
        return None
    moment = database_now(db)
    if attempt.finished_at is None:
        attempt.finished_at = moment
        attempt.terminal_reason = code
    else:
        code = attempt.terminal_reason
    if exit_confirmed and attempt.exit_confirmed_at is None:
        attempt.exit_confirmed_at = moment
        attempt.released_at = moment
    request = db.execute(
        select(ReportExportRequest).where(ReportExportRequest.id == request_id).with_for_update()
    ).scalar_one()
    if request.finished_at is None and request.attempt_count == attempt.attempt_number:
        if decide(_POLICY, request.attempt_count, retryable=code in TRANSIENT_FAILURES) is not None:
            request.state = "queued"
        else:
            request.state = "failed"
            request.failure_code = code
            request.finished_at = database_now(db)
        request.control_revision += 1
    db.flush()
    return request.state
