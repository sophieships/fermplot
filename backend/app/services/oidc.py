"""Resolve a validated institutional identity within a credential transaction."""

from uuid import UUID

from authlib.oidc.core import CodeIDToken
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.auth import session_live
from app.core.demo_access import is_demo_address
from app.core.emails import normalize_email
from app.core.oidc import Provider
from app.models.domain import (
    AccessRequest,
    AuditAction,
    OidcIdentity,
    TargetType,
    User,
    UserSession,
)
from app.services.access_requests import PENDING
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.identity_audit import record_user_created
from app.services.sessions import session_from_refresh_cookie
from app.services.users import lock_user


class SignInDenied(Exception):
    """An institutional identity cannot be used for this operation."""


def _active(user: User | None) -> User:
    if user is None or not user.is_active or is_demo_address(user.email):
        raise SignInDenied
    return user


def link_owner(db: Session, cookie: str | None, expected: UUID | None = None) -> tuple[User, UUID]:
    """Lock the owner before the session, as for password replacement and revocation."""
    claims = session_from_refresh_cookie(cookie)
    if claims is None or claims.session_id is None or (expected and claims.session_id != expected):
        raise SignInDenied
    user = _active(lock_user(db, claims.subject))
    session_id = db.scalar(
        select(UserSession.id)
        .where(
            UserSession.id == claims.session_id,
            UserSession.user_id == user.id,
            UserSession.current_token_id == claims.token_id,
            session_live(),
        )
        .with_for_update()
    )
    if session_id is None or claims.expired:
        raise SignInDenied
    return user, session_id


def _register(db: Session, request: Request, config: Provider, claims: CodeIDToken) -> User:
    raw = claims.get("email")
    if claims.get("email_verified") is not True or not isinstance(raw, str):
        raise SignInDenied
    try:
        email = normalize_email(raw)
    except ValueError:
        raise SignInDenied from None
    local, _, domain = email.partition("@")
    if (
        not local
        or "\x00" in email
        or domain not in config.domains
        or "@" in domain
        or is_demo_address(email)
    ):
        raise SignInDenied
    if db.scalar(select(User.id).where(User.email == email)) or db.scalar(
        select(AccessRequest.id).where(
            AccessRequest.email == email, AccessRequest.status == PENDING
        )
    ):
        raise SignInDenied
    user = User(email=email, display_name=local, is_active=True)
    db.add(user)
    db.flush()
    record_user_created(
        db,
        AuditContext.from_request(request, user),
        user,
        platform_roles=[],
        via="oidc",
        strict=True,
    )
    return user


def resolve_identity(
    db: Session, request: Request, config: Provider, claims: CodeIDToken, owner: User | None
) -> User:
    """An email claim can create a new account, never select an existing one."""
    subject = claims["sub"]
    if len(subject) > 255 or "\x00" in subject:
        raise SignInDenied
    identity = db.get(OidcIdentity, (config.issuer, subject))
    if identity is not None:
        if owner is not None and identity.user_id != owner.id:
            raise SignInDenied
        return _active(lock_user(db, identity.user_id))
    if owner is None:
        user = _register(db, request, config, claims)
    else:
        user = owner
        if (
            db.scalar(select(OidcIdentity.subject).where(OidcIdentity.user_id == user.id))
            is not None
        ):
            raise SignInDenied
        log_event(
            db,
            ctx=AuditContext.from_request(request, user),
            action=AuditAction.UPDATE,
            target_type=TargetType.USER,
            target_id=str(user.id),
            after={"event": "oidc_linked"},
            strict=True,
        )
    db.add(OidcIdentity(issuer=config.issuer, subject=subject, user_id=user.id))
    return user
