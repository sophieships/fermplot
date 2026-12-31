"""Mint, list and revoke delegated credentials without ever retaining a secret."""

from __future__ import annotations

from collections.abc import Collection
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.auth import (
    CREDENTIAL_LIST_LIMIT,
    MAXIMUM_ACTIVE_PER_USER_WORKSPACE,
    delegated_credential_is_live,
    delegated_credential_live,
    issue_secret,
    session_is_live,
    workspace_not_found,
)
from app.core.clock import transaction_now
from app.core.digests import sha256_hex, short_fingerprint
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.roles import role_at_least
from app.models.domain import (
    AuditAction,
    CredentialRevocationReason,
    DelegatedCredential,
    DelegatedCredentialRun,
    DelegatedCredentialScope,
    DelegatedCredentialUsage,
    DelegatedResourceMode,
    DelegatedScope,
    Role,
    Run,
    TargetType,
    User,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal
from app.schemas.delegated_credentials import (
    DelegatedCredentialCreate,
    DelegatedCredentialSummary,
    DelegatedStatus,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.command_receipts import advisory_lock_key

ISSUANCE_LOCK = "delegated_credential.issue"
MINTING_ROLE = "scientist"
EXPORT_GRANT_ROLE = "admin"


class DelegatedCredentialLimitReached(Refusal):
    """The bearer already holds the maximum active credentials in this workspace."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.CONFLICT, "delegated_credential_limit_reached")


def _status(db: Session, credential: DelegatedCredential) -> DelegatedStatus:
    if delegated_credential_is_live(db, credential.id):
        return "active"
    return "revoked" if credential.revoked_at is not None else "expired"


def summarize(db: Session, credential: DelegatedCredential) -> DelegatedCredentialSummary:
    """Describe a credential for the settings surface, reading nothing secret."""
    scopes = sorted(
        scope
        for (scope,) in db.query(DelegatedCredentialScope.scope).filter(
            DelegatedCredentialScope.credential_id == credential.id
        )
    )
    run_ids = sorted(
        (
            run_id
            for (run_id,) in db.query(DelegatedCredentialRun.run_id).filter(
                DelegatedCredentialRun.credential_id == credential.id
            )
        ),
        key=str,
    )
    last_used_at = (
        db.query(DelegatedCredentialUsage.last_used_at)
        .filter(DelegatedCredentialUsage.credential_id == credential.id)
        .scalar()
    )
    return DelegatedCredentialSummary(
        id=credential.id,
        name=credential.name,
        fingerprint=credential.fingerprint,
        workspace_id=credential.workspace_id,
        role_ceiling=credential.role_ceiling,
        resource_mode=DelegatedResourceMode(credential.resource_mode).value,
        scopes=scopes,
        run_ids=run_ids,
        includes_future_study_runs=credential.resource_mode == "workspace"
        and "files:stage" not in scopes,
        status=_status(db, credential),
        issued_at=credential.issued_at,
        expires_at=credential.expires_at,
        revoked_at=credential.revoked_at,
        last_used_at=last_used_at,
    )


def audit_snapshot(summary: DelegatedCredentialSummary) -> dict[str, object]:
    """Describe a credential for an audit row: identity and ceiling, never the secret."""
    return {
        "fingerprint": summary.fingerprint,
        "name": summary.name,
        "role_ceiling": summary.role_ceiling,
        "resource_mode": summary.resource_mode,
        "scopes": summary.scopes,
        "run_count": len(summary.run_ids),
        "status": summary.status,
        "expires_at": summary.expires_at.isoformat(),
    }


def list_credentials(
    db: Session, *, user_id: UUID, workspace_id: UUID
) -> list[DelegatedCredentialSummary]:
    """List the caller's own credentials in one workspace, live ones first.

    Revoked and expired rows are kept forever and nothing bounds how many a user
    accumulates, so the page is capped. Live means unrevoked *and* unexpired: a credential
    that can still authenticate must be on the page for the holder to revoke it, and
    ordering only by revocation would let a hundred lapsed rows push a valid one off.
    """
    credentials = (
        db.query(DelegatedCredential)
        .filter(
            DelegatedCredential.user_id == user_id,
            DelegatedCredential.workspace_id == workspace_id,
        )
        .order_by(
            delegated_credential_live().desc(),
            DelegatedCredential.issued_at.desc(),
            DelegatedCredential.id.desc(),
        )
        .limit(CREDENTIAL_LIST_LIMIT)
        .all()
    )
    return [summarize(db, credential) for credential in credentials]


def _resolve_fixed_runs(db: Session, workspace_id: UUID, run_ids: list[UUID]) -> list[UUID]:
    """Return the requested runs, hiding any that this workspace cannot see.

    Raises:
        HTTPException: 404 with the generic hidden-object body.
    """
    visible = {
        run_id
        for (run_id,) in db.query(Run.id).filter(
            Run.workspace_id == workspace_id, Run.id.in_(run_ids)
        )
    }
    if visible != set(run_ids):
        raise workspace_not_found()
    return sorted(visible, key=str)


def _lock_issuing_authority(
    db: Session,
    workspace_id: UUID,
    actor: Principal,
    *,
    scopes: Collection[str] = (),
) -> None:
    # A revocation sweep must either see the new credential or finish before this check.
    workspace_status = db.scalar(
        select(Workspace.status).where(Workspace.id == workspace_id).with_for_update(read=True)
    )
    if workspace_status != "active":
        raise NotVisible()
    user_active = db.scalar(
        select(User.is_active).where(User.id == actor.id).with_for_update(read=True)
    )
    if user_active is not True or not session_is_live(db, actor.session_id, actor.id):
        raise HTTPException(status_code=401, detail={"code": "credential_revoked"})
    role = db.scalar(
        select(Role.name)
        .join(WorkspaceMembership, WorkspaceMembership.role_id == Role.id)
        .where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == actor.id,
            WorkspaceMembership.is_active.is_(True),
        )
    )
    if role is None:
        raise NotVisible()
    required_role = (
        EXPORT_GRANT_ROLE if DelegatedScope.EXPORT_READ.value in scopes else MINTING_ROLE
    )
    if not role_at_least(role, required_role):
        raise Refusal(RefusalKind.FORBIDDEN, "workspace_permission_denied")


def create_credential(
    db: Session,
    *,
    actor: Principal,
    audit: AuditContext,
    workspace_id: UUID,
    request: DelegatedCredentialCreate,
) -> tuple[DelegatedCredential, str]:
    """Stage one credential and return it with the secret the caller must show once.

    Issuance for one bearer in one workspace is serialized on its own advisory lock,
    taken after the issuer's workspace and account locks. Counting the active
    credentials and inserting the new one are otherwise separate statements, so two
    requests carrying different idempotency keys could both see the last free slot.

    Raises:
        DelegatedCredentialLimitReached: The bearer is already at the active ceiling.
        NotVisible: The workspace or membership is no longer active.
        Refusal: The holder no longer meets the minting role.
        HTTPException: The holder's session is revoked or a requested run is hidden.
    """
    _lock_issuing_authority(db, workspace_id, actor, scopes=request.scopes)
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": advisory_lock_key(workspace_id, actor.id, ISSUANCE_LOCK)},
    )
    now = transaction_now(db)
    active = (
        db.query(DelegatedCredential)
        .filter(
            DelegatedCredential.user_id == actor.id,
            DelegatedCredential.workspace_id == workspace_id,
            delegated_credential_live(),
        )
        .count()
    )
    if active >= MAXIMUM_ACTIVE_PER_USER_WORKSPACE:
        raise DelegatedCredentialLimitReached()

    run_ids = (
        _resolve_fixed_runs(db, workspace_id, request.run_ids)
        if request.resource_mode == "runs"
        else []
    )
    secret = issue_secret()
    digest = sha256_hex(secret.encode())
    credential = DelegatedCredential(
        id=uuid4(),
        workspace_id=workspace_id,
        user_id=actor.id,
        name=request.name,
        secret_hash=digest,
        fingerprint=short_fingerprint(digest.encode()),
        role_ceiling=request.role_ceiling,
        resource_mode=request.resource_mode,
        issued_at=now,
        expires_at=now + timedelta(days=request.expires_in_days),
    )
    db.add(credential)
    db.add_all(
        DelegatedCredentialScope(credential_id=credential.id, scope=scope)
        for scope in sorted(set(request.scopes))
    )
    db.add_all(
        DelegatedCredentialRun(
            credential_id=credential.id, run_id=run_id, workspace_id=workspace_id
        )
        for run_id in run_ids
    )
    db.flush()
    log_event(
        db,
        ctx=audit,
        action=AuditAction.CREATE,
        target_type=TargetType.DELEGATED_CREDENTIAL,
        target_id=str(credential.id),
        after=audit_snapshot(summarize(db, credential)),
        workspace_id=workspace_id,
        strict=True,
    )
    return credential, secret


def _revoke_locked(
    db: Session,
    credential: DelegatedCredential,
    *,
    audit: AuditContext,
    reason: CredentialRevocationReason,
) -> None:
    before = audit_snapshot(summarize(db, credential))
    credential.revoked_at = transaction_now(db)
    credential.revoked_reason = reason
    db.flush()
    log_event(
        db,
        ctx=audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.DELEGATED_CREDENTIAL,
        target_id=str(credential.id),
        before=before,
        after={**audit_snapshot(summarize(db, credential)), "revoked_reason": reason},
        workspace_id=credential.workspace_id,
        strict=True,
    )


def revoke_credential(
    db: Session,
    *,
    audit: AuditContext,
    credential_id: UUID,
    reason: CredentialRevocationReason,
    workspace_id: UUID | None = None,
    holder_id: UUID | None = None,
) -> DelegatedCredential:
    """Revoke one credential inside the caller's command transaction.

    ``workspace_id`` and ``holder_id`` narrow which credential the caller can see; a
    credential outside them is the generic not-found.

    Raises:
        NotVisible: No credential the caller can see has this id.
    """
    query = db.query(DelegatedCredential).filter(DelegatedCredential.id == credential_id)
    if workspace_id is not None:
        query = query.filter(DelegatedCredential.workspace_id == workspace_id)
    if holder_id is not None:
        query = query.filter(DelegatedCredential.user_id == holder_id)
    credential = query.populate_existing().with_for_update().first()
    if credential is None:
        raise NotVisible()
    if credential.revoked_at is None:
        _revoke_locked(db, credential, audit=audit, reason=reason)
    return credential


def revoke_ended_credentials(
    db: Session,
    *,
    audit: AuditContext,
    reason: CredentialRevocationReason,
    user_id: UUID | None = None,
    workspace_id: UUID | None = None,
) -> int:
    """Revoke every unrevoked credential whose authority an identity change just ended.

    Returns:
        How many credentials were revoked.

    Raises:
        ValueError: Neither a holder nor a workspace was named.
    """
    if user_id is None and workspace_id is None:
        raise ValueError("Name the holder, the workspace or both")
    query = db.query(DelegatedCredential).filter(DelegatedCredential.revoked_at.is_(None))
    if user_id is not None:
        query = query.filter(DelegatedCredential.user_id == user_id)
    if workspace_id is not None:
        query = query.filter(DelegatedCredential.workspace_id == workspace_id)
    credentials = query.order_by(DelegatedCredential.id).populate_existing().with_for_update().all()
    for credential in credentials:
        _revoke_locked(db, credential, audit=audit, reason=reason)
    return len(credentials)
