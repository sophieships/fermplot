"""Sign-up requests, their approval, and the invite links approval hands out.

These helpers write the rows; the endpoints own the transaction boundary and the
HTTP mapping of the errors raised here, the same split as ``services.users``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.tokens import (
    TokenType,
    decode_token,
    InvalidToken,
    invite_ttl,
    issue_invite_token,
    password_fingerprint,
)
from app.db.ensure_demo_workspace import DEMO_WORKSPACE_SLUG
from app.models.domain import (
    AccessRequest,
    Role,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.services.users import DuplicateEmailError, UserServiceError, _role_by_name

logger = logging.getLogger(__name__)

PENDING = "pending"
APPROVED = "approved"
DECLINED = "declined"
STATUSES: frozenset[str] = frozenset({PENDING, APPROVED, DECLINED})

PLATFORM_ADMIN_ROLE = "admin"
WORKSPACE_ADMIN_ROLE = "admin"
DEMO_WORKSPACE_ROLE = "scientist"
ACTIVE_STATUS = "active"
MAX_WORKSPACE_NAME_LENGTH = 255
MAX_SLUG_LENGTH = 80
FALLBACK_SLUG = "lab"


class AccessRequestNotFoundError(UserServiceError):
    """Raised when no request matches the requested ID."""


class AccessRequestNotPendingError(UserServiceError):
    """Raised when a decision is attempted on a request already decided."""


class InvalidInviteError(Exception):
    """Raised for every invite the account can no longer honour: expired, used, unknown."""


@dataclass(frozen=True)
class IssuedInvite:
    """One invite token and when it stops being accepted.

    Attributes:
        token: The encoded invite JWT.
        expires_at: When the token stops being accepted.
    """

    token: str
    expires_at: datetime


@dataclass(frozen=True)
class ApprovalResult:
    """What approving a request created.

    Attributes:
        user: The new account.
        workspace: The workspace created for it, which it administers.
        demo_workspace: The demo workspace it was also admitted to, if any.
    """

    user: User
    workspace: Workspace
    demo_workspace: Workspace | None


def _now() -> datetime:
    return datetime.now(UTC)


def _pending_request_for(db: Session, email: str) -> AccessRequest | None:
    return (
        db.query(AccessRequest)
        .filter(AccessRequest.email == email, AccessRequest.status == PENDING)
        .first()
    )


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
    """Record a sign-up request, or quietly do nothing when one would be redundant.

    Flushes but does not commit; the caller owns the transaction.

    Returns:
        The new pending row, or ``None`` when the address already holds an
        account or already has a pending request. Both are logged and neither
        is reported to the caller: the public endpoint answers identically so
        the form cannot be used to find out which addresses are known.
    """
    if _user_by_email(db, email) is not None:
        logger.info("Access request ignored: %s already has an account", email)
        return None
    if _pending_request_for(db, email) is not None:
        logger.info("Access request ignored: %s already has a pending request", email)
        return None

    request = AccessRequest(
        email=email,
        display_name=display_name,
        organization=organization,
        reason=reason,
        status=PENDING,
        created_at=_now(),
    )
    db.add(request)
    db.flush()
    return request


def list_access_requests(db: Session, status: str | None) -> list[AccessRequest]:
    """Return requests newest first, optionally filtered to one status."""
    query = db.query(AccessRequest)
    if status is not None:
        query = query.filter(AccessRequest.status == status)
    rows = query.all()
    # Sorted here rather than in SQL so the answer is the same whatever the
    # session behind ``db`` is; the table is small by nature.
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
    if workspace_name and workspace_name.strip():
        return workspace_name.strip()
    if request.organization and request.organization.strip():
        return request.organization.strip()
    suffix = "'s Lab"
    # The request's display_name is allowed the full column width, so the
    # suffix has to come out of the name, not overflow Workspace.name.
    return f"{request.display_name[: MAX_WORKSPACE_NAME_LENGTH - len(suffix)].rstrip()}{suffix}"


def _claim_pending(db: Session, request: AccessRequest, *, status: str, decided_by: UUID) -> None:
    """Flip ``pending`` to ``status`` only if it is still pending, atomically.

    A conditional UPDATE rather than a read-then-write: two administrators
    deciding the same request at once must not both succeed, and the in-memory
    status check alone cannot see the other session's write.

    Raises:
        AccessRequestNotPendingError: If the row was no longer pending.
    """
    if request.status != PENDING:
        raise AccessRequestNotPendingError(f"Access request {request.id} is {request.status}")
    decided_at = _now()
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


def approve_access_request(
    db: Session,
    request: AccessRequest,
    *,
    decided_by: UUID,
    platform_admin: bool,
    grant_demo_workspace: bool,
    workspace_name: str | None,
) -> ApprovalResult:
    """Turn a pending request into an account with a workspace of its own.

    Flushes but does not commit; the caller owns the transaction.

    The account is created without a password: the invite the caller issues
    afterwards is how the person sets one, and ``is_active`` is true from the
    start so that invite resolves to a usable account.

    Raises:
        AccessRequestNotPendingError: If the request was already decided,
            including by another session racing this one.
        DuplicateEmailError: If the address gained an account since the request
            was made.
        UnknownRoleError: If the role vocabulary is missing a required row.
        IntegrityError: Re-raised for a constraint violation the checks above
            could not see — a concurrent account create for the same address
            or a concurrent slug collision. The caller owns the rollback.
    """
    if _user_by_email(db, request.email) is not None:
        raise DuplicateEmailError(request.email)
    # Claimed first, before anything is created, so the losing side of a race
    # has nothing to roll back.
    _claim_pending(db, request, status=APPROVED, decided_by=decided_by)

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
        demo_workspace = db.query(Workspace).filter(Workspace.slug == DEMO_WORKSPACE_SLUG).first()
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
            logger.info("No %s workspace to admit %s to", DEMO_WORKSPACE_SLUG, user.id)

    if platform_role is not None:
        db.add(UserRole(user_id=user.id, role_id=platform_role.id))

    request.user_id = user.id
    db.flush()
    return ApprovalResult(user=user, workspace=workspace, demo_workspace=demo_workspace)


def decline_access_request(
    db: Session, request: AccessRequest, *, decided_by: UUID
) -> AccessRequest:
    """Mark a pending request declined.

    Raises:
        AccessRequestNotPendingError: If the request was already decided,
            including by another session racing this one.
    """
    _claim_pending(db, request, status=DECLINED, decided_by=decided_by)
    db.flush()
    return request


def issue_invite(user: User) -> IssuedInvite:
    """Mint an invite for an account, bound to its current credential."""
    ttl = invite_ttl()
    token = issue_invite_token(
        user.id,
        password_fingerprint=password_fingerprint(user.password_hash),
        ttl=ttl,
    )
    return IssuedInvite(token=token, expires_at=_now() + ttl)


def resolve_invite(db: Session, token: str) -> User:
    """Return the account an invite token can still set a password for.

    Raises:
        InvalidInviteError: If the token is not a valid invite, names no active
            account, or was issued against a credential that has since changed
            — which is what "already used" looks like without a token store.
    """
    try:
        claims = decode_token(token, TokenType.INVITE)
    except InvalidToken as exc:
        raise InvalidInviteError(str(exc)) from exc
    user = db.query(User).filter(User.id == claims.subject).first()
    if user is None or not user.is_active:
        raise InvalidInviteError("Invite names no active account")
    if claims.password_fingerprint != password_fingerprint(user.password_hash):
        raise InvalidInviteError("Invite was already used or superseded")
    return user
