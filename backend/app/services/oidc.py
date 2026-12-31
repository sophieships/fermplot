"""Resolve a validated institutional identity within a credential transaction."""

from typing import LiteralString
from uuid import UUID

from authlib.oidc.core import CodeIDToken
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.auth import session_live
from app.core.demo_access import is_demo_address
from app.core.emails import normalize_email
from app.core.oidc import Provider
from app.core.passwords import verify_password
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
from app.services.sessions import live_session_user, session_from_refresh_cookie
from app.services.users import lock_user, retire_links


class SignInDenied(Exception):
    """Only static reason tags may reach the sign-in log."""

    def __init__(self, reason: LiteralString) -> None:
        self.reason = reason


def ordinary_session(db: Session, cookie: str | None) -> bool:
    user_id = live_session_user(db, cookie)
    user = db.get(User, user_id) if user_id is not None else None
    return user is not None and user.is_active and not is_demo_address(user.email)


def _active(user: User | None) -> User:
    if user is None or not user.is_active or is_demo_address(user.email):
        raise SignInDenied("disabled_user")
    return user


def link_owner(
    db: Session, cookie: str | None, expected: UUID | None = None, *, password: str | None = None
) -> tuple[User, UUID]:
    """Lock the owner before the session, as for password replacement and revocation."""
    claims = session_from_refresh_cookie(cookie)
    if claims is None or claims.session_id is None or (expected and claims.session_id != expected):
        raise SignInDenied("invalid_link_session")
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
        raise SignInDenied("invalid_link_session")
    # Only the callback has a session ID from a previously verified, single-use attempt.
    if expected is None and (password is None or not verify_password(password, user.password_hash)):
        raise SignInDenied("invalid_link_password")
    return user, session_id


def _register(db: Session, request: Request, config: Provider, claims: CodeIDToken) -> User:
    raw = claims.get("email")
    if claims.get("email_verified") is not True or not isinstance(raw, str):
        raise SignInDenied("unverified_or_missing_email")
    try:
        email = normalize_email(raw)
    except ValueError:
        raise SignInDenied("invalid_email") from None
    local, _, domain = email.partition("@")
    if (
        not local
        or "\x00" in email
        or domain not in config.domains
        or "@" in domain
        or is_demo_address(email)
    ):
        raise SignInDenied("domain_not_listed")
    if db.scalar(select(User.id).where(User.email == email)):
        raise SignInDenied("existing_account")
    if db.scalar(
        select(AccessRequest.id).where(
            AccessRequest.email == email, AccessRequest.status == PENDING
        )
    ):
        raise SignInDenied("pending_request")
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
        raise SignInDenied("invalid_subject")
    identity = db.get(OidcIdentity, (config.issuer, subject))
    if identity is not None:
        if owner is not None and identity.user_id != owner.id:
            raise SignInDenied("identity_already_linked")
        return _active(lock_user(db, identity.user_id))
    if owner is None:
        user = _register(db, request, config, claims)
    else:
        user = owner
        if (
            db.scalar(select(OidcIdentity.subject).where(OidcIdentity.user_id == user.id))
            is not None
        ):
            raise SignInDenied("identity_already_linked")
        # A replacement invitation issued during onboarding must expire once linking succeeds.
        retire_links(db, user)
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
