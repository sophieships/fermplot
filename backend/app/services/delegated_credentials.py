"""Mint, list and revoke delegated credentials without ever retaining a secret."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, text
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex, short_fingerprint
from app.core.authorization import workspace_not_found
from app.core.delegated_credentials import (
    CREDENTIAL_LIST_LIMIT,
    MAXIMUM_ACTIVE_PER_USER_WORKSPACE,
    database_now,
    issue_secret,
)
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    DelegatedCredential,
    DelegatedCredentialRun,
    DelegatedCredentialScope,
    DelegatedCredentialUsage,
    Run,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.delegated_credentials import (
    DelegatedCredentialCreate,
    DelegatedCredentialSummary,
)
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.command_receipts import advisory_lock_key

REVOKED_BY_HOLDER = "revoked_by_holder"
REVOKED_BY_WORKSPACE_ADMIN = "revoked_by_workspace_admin"
REVOKED_BY_PLATFORM_ADMIN = "revoked_by_platform_admin"
MEMBERSHIP_REVOKED = "membership_revoked"
USER_DEACTIVATED = "user_deactivated"
WORKSPACE_ARCHIVED = "workspace_archived"
ISSUANCE_LOCK = "delegated_credential.issue"


class DelegatedCredentialLimitReached(Refusal):
    """The bearer already holds the maximum active credentials in this workspace."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.CONFLICT, "delegated_credential_limit_reached")


def _status(credential: DelegatedCredential, now: datetime) -> str:
    if credential.revoked_at is not None:
        return "revoked"
    if credential.expires_at <= now:
        return "expired"
    return "active"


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
        resource_mode=credential.resource_mode,
        scopes=scopes,
        run_ids=run_ids,
        includes_future_study_runs=credential.resource_mode == "workspace",
        status=_status(credential, database_now(db)),
        issued_at=credential.issued_at,
        expires_at=credential.expires_at,
        revoked_at=credential.revoked_at,
        last_used_at=last_used_at,
    )


def audit_snapshot(summary: DelegatedCredentialSummary) -> dict:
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
            and_(
                DelegatedCredential.revoked_at.is_(None),
                DelegatedCredential.expires_at > func.now(),
            ).desc(),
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
    taken after the command's own key lock and the authority locks. Counting the active
    credentials and inserting the new one are otherwise separate statements, so two
    requests carrying different idempotency keys could both see the last free slot.

    Raises:
        DelegatedCredentialLimitReached: The bearer is already at the active ceiling.
        HTTPException: 404 when a requested run is not visible in this workspace.
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": advisory_lock_key(workspace_id, actor.id, ISSUANCE_LOCK)},
    )
    now = database_now(db)
    active = (
        db.query(DelegatedCredential)
        .filter(
            DelegatedCredential.user_id == actor.id,
            DelegatedCredential.workspace_id == workspace_id,
            DelegatedCredential.revoked_at.is_(None),
            DelegatedCredential.expires_at > now,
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
    db: Session, credential: DelegatedCredential, *, audit: AuditContext, reason: str
) -> None:
    before = audit_snapshot(summarize(db, credential))
    credential.revoked_at = database_now(db)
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
    reason: str,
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
    reason: str,
    user_id: UUID | None = None,
    workspace_id: UUID | None = None,
) -> int:
    """Revoke every unrevoked credential whose authority an identity change just ended.

    A delegated command, minting included, locks the workspace and the account ``FOR
    SHARE`` before its credential and membership. Call this after locking the workspace
    or the holder's account ``FOR UPDATE``: that lock waits for any mint already past its
    authority check to commit, so this sweep sees the new credential, and refuses any
    later mint. Change the membership row only afterwards; locking it before the
    credentials deadlocks against a running command.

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
    credentials = (
        query.order_by(DelegatedCredential.id).populate_existing().with_for_update().all()
    )
    for credential in credentials:
        _revoke_locked(db, credential, audit=audit, reason=reason)
    return len(credentials)
