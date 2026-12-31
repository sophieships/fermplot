"""Sign-up requests, their approval, and the invite links approval hands out.

These helpers flush; the endpoints own the transaction and the HTTP error mapping.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.demo_access import demo_workspace_slug
from app.core.digests import short_fingerprint
from app.core.tokens import (
    InvalidToken,
    TokenClaims,
    TokenType,
    decode_token,
    invite_ttl,
    issue_invite_token,
)
from app.kernel.refusals import Refusal, RefusalKind
from app.models.core import AccessRequestStatus
from app.models.domain import (
    AccessRequest,
    OidcIdentity,
    Role,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.services.command_receipts import IdempotencyKeyMismatchError
from app.services.users import (
    DuplicateEmailError,
    UserServiceError,
    _role_by_name,
    link_is_current,
    lock_user,
    retire_links,
)

logger = logging.getLogger(__name__)

PENDING = "pending"
APPROVED = "approved"
DECLINED = "declined"

PLATFORM_ADMIN_ROLE = "admin"
WORKSPACE_ADMIN_ROLE = "admin"
DEMO_WORKSPACE_ROLE = "viewer"
ACTIVE_STATUS = "active"
MAX_WORKSPACE_NAME_LENGTH = 255
MAX_SLUG_LENGTH = 80
FALLBACK_SLUG = "lab"
PENDING_EMAIL_INDEX = "uq_access_requests_pending_email"


class AccessRequestNotFoundError(UserServiceError):
    """Raised when no request matches the requested ID."""


class AccessRequestNotPendingError(UserServiceError):
    """Raised when a decision is attempted on a request already decided."""


class AccessRequestConflictError(UserServiceError):
    """Raised when approval lost a concurrent create of the same address or slug."""


class InvalidInviteError(Exception):
    """Raised for every invite the account can no longer honour: expired, used, unknown."""


@dataclass(frozen=True)
class IssuedInvite:
    """One encoded invite JWT and when it stops being accepted."""

    token: str
    expires_at: datetime


@dataclass(frozen=True)
class ApprovalResult:
    """What approval created: the account, its workspace, and the demo workspace if admitted."""

    user: User
    workspace: Workspace
    demo_workspace: Workspace | None


def _constraint(exc: IntegrityError) -> str | None:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def _user_by_email(db: Session, email: str) -> User | None:
    return db.query(User).filter(User.email == email).first()


def submit_access_request(
    db: Session,
    *,
    email: str,
    display_name: str,
    organization: str | None,
    reason: str | None,
) -> AccessRequest | None:
    """Record a sign-up request and flush it.

    Returns:
        The new pending row, or ``None`` when the address already holds an
        account or a pending request; the public endpoint must answer
        identically so the form cannot reveal which addresses are known.
    """
    if _user_by_email(db, email) is not None:
        logger.info("Access request ignored: an account already exists")
        return None

    request = AccessRequest(
        email=email,
        display_name=display_name,
        organization=organization,
        reason=reason,
        status=PENDING,
        created_at=utc_now(),
    )
    try:
        with db.begin_nested():
            db.add(request)
            db.flush()
    except IntegrityError as exc:
        if _constraint(exc) != PENDING_EMAIL_INDEX:
            raise
        logger.info("Access request ignored: a pending request already exists")
        return None
    return request


def list_access_requests(db: Session, status: str | None) -> list[AccessRequest]:
    """Return requests newest first, optionally filtered to one status."""
    query = db.query(AccessRequest)
    if status is not None:
        query = query.filter(AccessRequest.status == status)
    rows = query.all()
    earliest = datetime.min.replace(tzinfo=UTC)
    return sorted(rows, key=lambda row: row.created_at or earliest, reverse=True)


def get_access_request(db: Session, request_id: UUID) -> AccessRequest:
    """Load one request by ID.

    Raises:
        AccessRequestNotFoundError: If no row has that ID.
    """
    request = db.query(AccessRequest).filter(AccessRequest.id == request_id).first()
    if request is None:
        raise AccessRequestNotFoundError(f"No access request {request_id}")
    return request


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:MAX_SLUG_LENGTH].strip("-") or FALLBACK_SLUG


def _unique_workspace_slug(db: Session, name: str) -> str:
    """Return ``slugify(name)``, suffixed with a counter if that slug is taken."""
    base = _slugify(name)
    candidate = base
    suffix = 2
    while db.query(Workspace).filter(Workspace.slug == candidate).first() is not None:
        candidate = f"{base[: MAX_SLUG_LENGTH - len(str(suffix)) - 1]}-{suffix}"
        suffix += 1
    return candidate


def _workspace_name_for(request: AccessRequest, workspace_name: str | None) -> str:
    if workspace_name is not None and workspace_name.strip():
        return workspace_name.strip()
    organization = request.organization
    if organization is not None and organization.strip():
        return organization.strip()
    suffix = "'s Lab"
    # Truncate the name, not the suffix, so the result fits Workspace.name.
    return f"{request.display_name[: MAX_WORKSPACE_NAME_LENGTH - len(suffix)].rstrip()}{suffix}"


def _claim_pending(
    db: Session, request: AccessRequest, *, status: AccessRequestStatus, decided_by: UUID
) -> datetime:
    """Flip ``pending`` to ``status`` atomically, so concurrent decisions cannot both succeed.

    Returns:
        The decision time written to the request.

    Raises:
        AccessRequestNotPendingError: If the row was no longer pending.
    """
    if request.status != PENDING:
        raise AccessRequestNotPendingError(f"Access request {request.id} is {request.status}")
    decided_at = utc_now()
    claimed = (
        db.query(AccessRequest)
        .filter(AccessRequest.id == request.id, AccessRequest.status == PENDING)
        .update(
            {
                AccessRequest.status: status,
                AccessRequest.decided_at: decided_at,
                AccessRequest.decided_by_user_id: decided_by,
            }
        )
    )
    if claimed != 1:
        raise AccessRequestNotPendingError(f"Access request {request.id} was decided concurrently")
    request.status = status
    request.decided_at = decided_at
    request.decided_by_user_id = decided_by
    return decided_at


def approve_access_request(
    db: Session,
    request: AccessRequest,
    *,
    decided_by: UUID,
    platform_admin: bool,
    grant_demo_workspace: bool,
    workspace_name: str | None,
    idempotency_key: str | None = None,
    request_hash: str | None = None,
) -> ApprovalResult:
    """Turn a pending request into an active, password-less account with its own workspace.

    ``idempotency_key`` and ``request_hash`` are kept on the request so
    ``replayed_approval`` can answer the same key again.

    Raises:
        AccessRequestNotPendingError: If the request was already decided.
        DuplicateEmailError: If the address gained an account since the request.
        UnknownRoleError: If the role vocabulary is missing a required row.
        IntegrityError: For a concurrent create of the same address or slug;
            the caller owns the rollback.
    """
    if _user_by_email(db, request.email) is not None:
        raise DuplicateEmailError(request.email)
    decided_at = _claim_pending(db, request, status=APPROVED, decided_by=decided_by)
    request.invite_expires_at = decided_at + invite_ttl()
    if idempotency_key is not None:
        request.approval_idempotency_key = idempotency_key
        request.approval_request_hash = request_hash

    workspace_role = _role_by_name(db, WORKSPACE_ADMIN_ROLE)
    demo_role = _role_by_name(db, DEMO_WORKSPACE_ROLE)
    platform_role: Role | None = _role_by_name(db, PLATFORM_ADMIN_ROLE) if platform_admin else None

    user = User(
        email=request.email,
        display_name=request.display_name,
        password_hash=None,
        is_active=True,
    )
    db.add(user)
    db.flush()

    name = _workspace_name_for(request, workspace_name)
    workspace = Workspace(slug=_unique_workspace_slug(db, name), name=name, status=ACTIVE_STATUS)
    db.add(workspace)
    db.flush()
    db.add(
        WorkspaceMembership(
            workspace_id=workspace.id,
            user_id=user.id,
            role_id=workspace_role.id,
            is_active=True,
        )
    )

    demo_workspace: Workspace | None = None
    if grant_demo_workspace:
        demo_slug = demo_workspace_slug()
        demo_workspace = (
            db.query(Workspace)
            .filter(Workspace.slug == demo_slug, Workspace.status == ACTIVE_STATUS)
            .first()
        )
        if demo_workspace is not None:
            db.add(
                WorkspaceMembership(
                    workspace_id=demo_workspace.id,
                    user_id=user.id,
                    role_id=demo_role.id,
                    is_active=True,
                )
            )
        else:
            logger.info("No active %s workspace to admit %s to", demo_slug, user.id)

    if platform_role is not None:
        db.add(UserRole(user_id=user.id, role_id=platform_role.id))

    request.user_id = user.id
    db.flush()
    return ApprovalResult(user=user, workspace=workspace, demo_workspace=demo_workspace)


def replayed_approval(
    db: Session,
    request: AccessRequest,
    *,
    decided_by: UUID,
    idempotency_key: str | None,
    request_hash: str,
) -> User | None:
    """Return the account this decider's key already approved, or ``None`` if it approved none.

    Raises:
        IdempotencyKeyMismatchError: The key approved this request with other options.
    """
    if (
        idempotency_key is None
        or request.approval_idempotency_key != idempotency_key
        or request.decided_by_user_id != decided_by
        or request.user_id is None
    ):
        return None
    if request.approval_request_hash != request_hash:
        raise IdempotencyKeyMismatchError(idempotency_key)
    return db.get(User, request.user_id)


def decline_access_request(
    db: Session, request: AccessRequest, *, decided_by: UUID
) -> AccessRequest:
    """Mark a pending request declined.

    Raises:
        AccessRequestNotPendingError: If the request was already decided.
    """
    _claim_pending(db, request, status=DECLINED, decided_by=decided_by)
    db.flush()
    return request


def _credential_fingerprint(password_hash: str | None) -> str:
    return short_fingerprint((password_hash or "").encode())


def issue_invite(user: User) -> IssuedInvite:
    """Mint an invite for an account, bound to its current credential and link generation."""
    ttl = invite_ttl()
    token = issue_invite_token(
        user.id,
        password_fingerprint=_credential_fingerprint(user.password_hash),
        link_generation=user.link_generation,
        ttl=ttl,
    )
    return IssuedInvite(token=token, expires_at=utc_now() + ttl)


def approval_invite(request: AccessRequest) -> IssuedInvite:
    """Sign the invite an approved request hands out; every call signs the same link.

    The link is re-signed from the request's decision, never stored. It is bound to the
    password-less account approval created at link generation 0, so it dies once the
    password is set or a later link is issued.
    """
    user_id, decided_at, expires_at = (
        request.user_id,
        request.decided_at,
        request.invite_expires_at,
    )
    if user_id is None or decided_at is None or expires_at is None:
        raise ValueError(f"Access request {request.id} was not approved with an invite")
    token = issue_invite_token(
        user_id,
        password_fingerprint=_credential_fingerprint(None),
        link_generation=0,
        ttl=expires_at - decided_at,
        issued_at=decided_at,
        token_id=request.id.hex,
    )
    return IssuedInvite(token=token, expires_at=expires_at)


def reissue_invite(db: Session, user: User, *, password_allowed: bool) -> IssuedInvite:
    """Retire the locked account's earlier links and mint a fresh invite.

    Raises:
        Refusal: ``409 user_has_password`` if the account already has a usable credential.
    """
    linked = select(OidcIdentity.user_id).where(OidcIdentity.user_id == user.id)
    has_login = (
        user.password_hash is not None if password_allowed else db.scalar(linked) is not None
    )
    if has_login:
        raise Refusal(RefusalKind.CONFLICT, "user_has_password")
    retire_links(db, user)
    return issue_invite(user)


def _decode_invite(token: str) -> TokenClaims:
    try:
        return decode_token(token, TokenType.INVITE)
    except InvalidToken as exc:
        raise InvalidInviteError(str(exc)) from exc


def _validate_invite(user: User | None, claims: TokenClaims) -> User:
    if user is None or not user.is_active:
        raise InvalidInviteError("Invite names no active account")
    if claims.expired:
        raise InvalidInviteError("Invite expired while it waited for the account")
    if not link_is_current(user, claims):
        raise InvalidInviteError("Invite was already used or superseded")
    return user


def resolve_invite(db: Session, token: str) -> User:
    """Preview the active account whose current credential still matches the link.

    Raises:
        InvalidInviteError: If the link is invalid, expired, superseded, or used.
    """
    claims = _decode_invite(token)
    user = db.query(User).filter(User.id == claims.subject).first()
    return _validate_invite(user, claims)


def redeem_invite(db: Session, token: str) -> User:
    """Lock and validate the account before replacing its credential in this transaction.

    The caller holds the lock through password replacement and session creation to commit.

    Raises:
        InvalidInviteError: If the link is invalid, expired, superseded, or used.
    """
    claims = _decode_invite(token)
    user = lock_user(db, claims.subject)
    return _validate_invite(user, claims)
