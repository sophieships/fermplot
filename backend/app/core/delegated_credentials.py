"""Hash-only delegated credentials: secret format, live resolution and resource ceilings."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, and_, func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Query, Session

from app.core.digests import sha256_hex
from app.core.env import env_int
from app.kernel.wire import DELEGATED_SECRET_PATTERN, DELEGATED_SECRET_PREFIX, NO_STORE
from app.db.database import SessionLocal
from app.models.domain import (
    DelegatedCredential,
    DelegatedCredentialRun,
    DelegatedCredentialScope,
    DelegatedCredentialUsage,
    Run,
    User,
)
from app.schemas.auth import DelegatedGrant, Principal

SECRET_BYTES = 32
DEFAULT_TTL_DAYS = 30
MAXIMUM_TTL_DAYS = 90
MAXIMUM_ACTIVE_PER_USER_WORKSPACE = 20
CREDENTIAL_LIST_LIMIT = 100
DEFAULT_LAST_USE_INTERVAL_SECONDS = 3600
LOCK_TIMEOUT_MS = 2000
STATEMENT_TIMEOUT_MS = 5000
INVALID_TOKEN_DETAIL = {"code": "invalid_token"}
AUTHORITY_BUSY_DETAIL = {"code": "delegated_authority_busy"}
DELEGATED_CHALLENGE = {"WWW-Authenticate": "Bearer", **NO_STORE}
AUTHORITY_BUSY_HEADERS = {"Retry-After": "1", **NO_STORE}
RESOURCE_DENIED_DETAIL = {"code": "delegated_resource_denied"}
DEFERRED_DENIED_DETAIL = {"code": "delegated_deferred_preparation_denied"}


class InvalidDelegatedCredential(Exception):
    """The presented secret is unknown, malformed, expired, revoked or inactive."""


def issue_secret() -> str:
    """Return a new delegated secret; the caller must show it once and keep no copy."""
    return DELEGATED_SECRET_PREFIX + secrets.token_urlsafe(SECRET_BYTES)


def looks_delegated(value: str | None) -> bool:
    """Return whether a presented credential selects delegated authentication."""
    return value is not None and value.startswith(DELEGATED_SECRET_PREFIX)


def last_use_interval() -> timedelta:
    """Return the minimum spacing between last-use writes from the environment."""
    return timedelta(seconds=env_int(
        "DELEGATED_LAST_USE_INTERVAL_SECONDS", default=DEFAULT_LAST_USE_INTERVAL_SECONDS,
        minimum=0, blank="default", invalid="must be an integer number of seconds",
        below_minimum="must be positive",
    ))


def bound_credential_session(db: Session) -> None:
    """Bound the waits this transaction may impose on a credential row.

    The guard share-locks the row a revocation takes exclusively. Without a ceiling a
    request queues behind that revocation for as long as it lasts, and the pool
    connection queues with it.
    """
    db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT_MS}ms'"))
    db.execute(text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT_MS}ms'"))


def authority_busy_error() -> HTTPException:
    """Return the 503 a caller receives when the credential row stayed locked."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=AUTHORITY_BUSY_DETAIL,
        headers=AUTHORITY_BUSY_HEADERS,
    )


def database_now(db: Session) -> datetime:
    """Return this transaction's database wall time.

    Whether a credential has run out is the database's decision, not an application
    host's: two hosts disagree with each other and either can lag the row it is judging.
    ``now()`` is the transaction's start instant, so every check inside one transaction
    reads the same moment.
    """
    return db.execute(text("SELECT now()")).scalar_one()


def delegated_credential_live() -> ColumnElement[bool]:
    """Return the one predicate, on the database clock, that a delegated credential is live.

    A credential is live until it is revoked or its expiry passes. Losing the authority it
    borrows revokes it, so an unrevoked row is also one whose holder and workspace still
    stand behind it. ``statement_timestamp()`` rather than ``now()``: a command checks its
    credential again just before it commits, and a delegation that lapsed while the command
    ran must fail that check, which the transaction's start instant never would.
    """
    return and_(
        DelegatedCredential.revoked_at.is_(None),
        DelegatedCredential.expires_at > func.statement_timestamp(),
    )


def delegated_credential_is_live(
    db: Session,
    credential_id: UUID,
    *,
    holder: tuple[UUID, UUID] | None = None,
    share_lock: bool = False,
) -> bool:
    """Return whether ``credential_id`` is live, and when ``holder`` is given, held by it.

    ``holder`` is the ``(user_id, workspace_id)`` the credential must belong to.
    ``share_lock`` holds the row until the transaction ends, so a revocation waits for it.
    """
    query = db.query(delegated_credential_live()).filter(DelegatedCredential.id == credential_id)
    if holder is not None:
        user_id, workspace_id = holder
        query = query.filter(
            DelegatedCredential.user_id == user_id,
            DelegatedCredential.workspace_id == workspace_id,
        )
    if share_lock:
        query = query.with_for_update(read=True)
    return bool(query.scalar())


def assert_credential_undisturbed(credential_id: UUID) -> None:
    """Withhold a produced response whose credential stopped being live while it ran.

    The dispatch guard releases its share lock before the endpoint runs, so a revocation
    can commit while a long read is still inside its query. Holding that lock for the
    whole request would park a pool connection behind every slow read; re-reading the
    credential once the response exists costs one statement and takes no lock, and the
    endpoint's body is discarded rather than sent.

    Raises:
        HTTPException: The shared 401 when the credential was revoked, expired or
            deleted between the dispatch decision and the response.
    """
    authority = SessionLocal()
    try:
        bound_credential_session(authority)
        live = delegated_credential_is_live(authority, credential_id)
    finally:
        authority.close()
    if not live:
        raise invalid_token_error()


def load_live_credential(db: Session, secret: str) -> DelegatedCredential:
    """Read the credential under a share lock, so a concurrent revocation waits for this read.

    Raises:
        InvalidDelegatedCredential: The secret is malformed, unknown, expired or revoked.
    """
    if DELEGATED_SECRET_PATTERN.match(secret) is None:
        raise InvalidDelegatedCredential("malformed secret")
    row = (
        db.query(DelegatedCredential, delegated_credential_live())
        .filter(DelegatedCredential.secret_hash == sha256_hex(secret.encode()))
        .populate_existing()
        .with_for_update(read=True, of=DelegatedCredential)
        .first()
    )
    if row is None:
        raise InvalidDelegatedCredential("unknown secret")
    credential, live = row
    if not live:
        raise InvalidDelegatedCredential(
            "revoked credential" if credential.revoked_at is not None else "expired credential"
        )
    return credential


def _grant_from(db: Session, credential: DelegatedCredential) -> DelegatedGrant:
    scopes = {
        scope
        for (scope,) in db.query(DelegatedCredentialScope.scope).filter(
            DelegatedCredentialScope.credential_id == credential.id
        )
    }
    run_ids = {
        run_id
        for (run_id,) in db.query(DelegatedCredentialRun.run_id).filter(
            DelegatedCredentialRun.credential_id == credential.id
        )
    }
    return DelegatedGrant(
        credential_id=credential.id,
        fingerprint=credential.fingerprint,
        workspace_id=credential.workspace_id,
        role_ceiling=credential.role_ceiling,
        resource_mode=credential.resource_mode,
        scopes=frozenset(scopes),
        run_ids=frozenset(run_ids),
        expires_at=credential.expires_at,
    )


def resolve_delegated_grant(db: Session, secret: str) -> tuple[DelegatedGrant, User]:
    """Return the live grant and its bearer, or refuse the secret.

    Raises:
        InvalidDelegatedCredential: The credential or its bearer is no longer usable.
    """
    credential = load_live_credential(db, secret)
    user = db.query(User).filter(User.id == credential.user_id).first()
    if user is None or not user.is_active:
        raise InvalidDelegatedCredential("inactive bearer")
    return _grant_from(db, credential), user


def last_use_due(db: Session, credential_id: UUID) -> bool:
    """Return whether this credential's last-use mark is older than the write interval."""
    last_used_at = (
        db.query(DelegatedCredentialUsage.last_used_at)
        .filter(DelegatedCredentialUsage.credential_id == credential_id)
        .scalar()
    )
    return last_used_at is None or last_used_at < datetime.now(UTC) - last_use_interval()


def record_last_use(engine, credential_id: UUID) -> None:
    """Write the bounded last-use mark on its own connection, outside the request's lock."""
    now = datetime.now(UTC)
    with engine.begin() as connection:
        connection.execute(
            insert(DelegatedCredentialUsage)
            .values(credential_id=credential_id, last_used_at=now)
            .on_conflict_do_update(
                index_elements=[DelegatedCredentialUsage.credential_id],
                set_={"last_used_at": now},
                where=DelegatedCredentialUsage.last_used_at < now - last_use_interval(),
            )
        )


def invalid_token_error() -> HTTPException:
    """Return the single 401 every unusable delegated credential shares."""
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=INVALID_TOKEN_DETAIL,
        headers=DELEGATED_CHALLENGE,
    )


def resource_denied_error() -> HTTPException:
    """Return the 403 a fixed-run credential receives instead of a hidden count."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=RESOURCE_DENIED_DETAIL,
        headers=NO_STORE,
    )


def restrict_delegated_resources(
    query: Query,
    workspace_column,
    principal: Principal,
) -> Query:
    """Narrow an already workspace-scoped query to a fixed-run credential's allow-list.

    Anything the allow-list cannot express by run lineage is refused rather than
    returned, so a query this ceiling does not understand can never widen it.
    """
    grant = principal.delegated
    if grant is None or grant.resource_mode != "runs":
        return query
    entity = workspace_column.class_
    if entity is Run:
        return query.filter(Run.id.in_(grant.run_ids))
    run_column = getattr(entity, "run_id", None)
    if run_column is None:
        raise resource_denied_error()
    return query.filter(run_column.in_(grant.run_ids))


def assert_inline_preparation(principal: Principal, preparation: str) -> None:
    """Refuse deferred preparation to a delegated credential.

    ``initiating_authority_fields`` stores the credential kind and its expiry but no
    credential identity, so ``restore_initiating_authority`` cannot hand the worker back
    the grant that publication must still hold, and every deferred publication under a
    delegation would report ``authorization_revoked`` however live the credential is.
    Inline preparation authorizes, prepares and commits inside the request that presented
    the secret.

    Raises:
        HTTPException: 403 ``delegated_deferred_preparation_denied``.
    """
    if preparation == "async" and principal.delegated is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=DEFERRED_DENIED_DETAIL,
            headers=NO_STORE,
        )


def assert_workspace_resource_mode(principal: Principal) -> None:
    """Refuse an experiment-wide read to a credential fixed to individual runs.

    Raises:
        HTTPException: 403 ``delegated_resource_denied``.
    """
    grant = principal.delegated
    if grant is not None and grant.resource_mode != "workspace":
        raise resource_denied_error()
