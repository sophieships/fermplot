"""Authentication dependencies with principal resolution support."""

import hashlib
import hmac
import logging
import os
from enum import Enum
from typing import Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.rate_limit import budget_identity
from app.core.tokens import InvalidToken, TokenType, decode_token
from app.db.database import get_db
from app.db.seeds.workspaces import PERSONAS_BY_KEY
from app.models.domain import (
    Role,
    ServicePrincipal,
    ServicePrincipalRole,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess

logger = logging.getLogger(__name__)

DEV_PRINCIPAL_ID = UUID("00000000-0000-0000-0000-000000000000")
ANONYMOUS_PRINCIPAL_ID = UUID("00000000-0000-0000-0000-000000000001")
AUTH_SERVICE_UNAVAILABLE_DETAIL = "Authentication service temporarily unavailable"
PRINCIPAL_DEACTIVATED_DETAIL = "Principal deactivated"
DEV_PERSONA_HEADER = "X-Dev-Persona"
DEV_PERSONA_COOKIE = "fermplot_dev_persona"
DEFAULT_DEV_PERSONA = "developer"
JWT_ACCESS_COOKIE = "fermplot_access"
JWT_CHALLENGE = {"WWW-Authenticate": "Bearer"}
MISSING_SESSION_TOKEN_DETAIL = "Missing session token"
INVALID_SESSION_TOKEN_DETAIL = "Invalid session token"


class AuthMode(str, Enum):
    """Supported authentication modes."""

    API_KEY = "api_key"
    JWT = "jwt"
    DISABLED = "disabled"


class InactiveServicePrincipalError(Exception):
    """Raised when a matched service principal has been deactivated."""


class InactiveUserError(Exception):
    """Raised when a session token names a user who has been deactivated."""


def get_auth_mode() -> AuthMode:
    """Get the current authentication mode from environment.

    Raises:
        RuntimeError: If AUTH_MODE=disabled when ENV is not development.
        RuntimeError: If AUTH_MODE is not one of the supported values.
    """
    mode = os.getenv("AUTH_MODE", "api_key")
    env = os.getenv("ENV", "production")

    if mode == "disabled" and env != "development":
        raise RuntimeError("AUTH_MODE=disabled only allowed when ENV=development")

    try:
        return AuthMode(mode)
    except ValueError as exc:
        valid_modes = ", ".join(auth_mode.value for auth_mode in AuthMode)
        raise RuntimeError(f"Invalid AUTH_MODE={mode!r}. Valid values: {valid_modes}.") from exc


def workspace_enforcement_enabled() -> bool:
    """Return whether the staged workspace authorization boundary is active."""
    raw_value = os.getenv("WORKSPACE_ENFORCEMENT_ENABLED")
    if raw_value in (None, ""):
        return False
    normalized = raw_value.lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise RuntimeError(
        "WORKSPACE_ENFORCEMENT_ENABLED must be 'true' or 'false'"
    )


def dev_persona_selection_enabled() -> bool:
    """Return whether development requests may select seeded human personas."""
    return (
        os.getenv("ENV") == "development"
        and os.getenv("AUTH_MODE") == AuthMode.DISABLED.value
        and workspace_enforcement_enabled()
    )


def _verify_api_key(api_key: str) -> bool:
    """Verify API key against stored hash."""
    expected_hash = os.getenv("API_KEY_HASH")
    if not expected_hash:
        dev_key = os.getenv("DEV_API_KEY")
        if dev_key:
            logger.warning(
                "Using DEV_API_KEY for development — this should never be deployed to production"
            )
            return hmac.compare_digest(api_key, dev_key)
        if os.getenv("AUTH_MODE", AuthMode.API_KEY.value) == AuthMode.API_KEY.value:
            logger.error(
                "API_KEY_HASH is not configured while AUTH_MODE=api_key; "
                "rejecting API key authentication"
            )
        return False

    key_hash = _hash_api_key(api_key)
    return hmac.compare_digest(key_hash, expected_hash)


def _hash_api_key(api_key: str) -> str:
    """Hash an API key using SHA-256."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def _extract_api_key(
    x_api_key: Optional[str],
    authorization: Optional[str],
) -> Optional[str]:
    """Extract an API key from either the dedicated header or Bearer auth."""
    if x_api_key:
        return x_api_key
    if authorization and authorization.startswith("Bearer "):
        return authorization[7:]
    return None


def _extract_access_token(request: Request, authorization: Optional[str]) -> Optional[str]:
    """Extract a session token from the access cookie, then from Bearer auth."""
    cookie_token = request.cookies.get(JWT_ACCESS_COOKIE)
    if cookie_token:
        return cookie_token
    if authorization and authorization.startswith("Bearer "):
        return authorization[7:]
    return None


def _load_token_user(db: Session, user_id: UUID) -> User | None:
    """Load the user a validated session token names, or ``None`` if it no longer exists.

    Raises:
        InactiveUserError: If the user exists but has been deactivated.
        HTTPException: 503 if the identity store cannot be read.
    """
    try:
        user = db.query(User).filter(User.id == user_id).first()
    except SQLAlchemyError:
        logger.exception("Failed to resolve user %s from a session token", user_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    if user is not None and not user.is_active:
        raise InactiveUserError(f"User {user.id} is inactive")
    return user


def _build_dev_principal() -> Principal:
    """Return the fixed development principal for disabled auth mode."""
    return Principal(
        id=DEV_PRINCIPAL_ID,
        display_name="dev",
        principal_type="service",
        roles=["admin"],
        platform_roles=["admin"],
        registered=False,
    )


def _build_anonymous_principal() -> Principal:
    """Return the fixed anonymous principal for unauthenticated requests."""
    return Principal(
        id=ANONYMOUS_PRINCIPAL_ID,
        display_name="anonymous",
        principal_type="service",
        roles=[],
        registered=False,
    )


def _resolve_dev_persona(db: Session, request: Request) -> Principal:
    """Resolve the gated development persona selected by header or cookie."""
    persona_key = (
        request.headers.get(DEV_PERSONA_HEADER)
        or request.cookies.get(DEV_PERSONA_COOKIE)
        or DEFAULT_DEV_PERSONA
    )
    persona = PERSONAS_BY_KEY.get(persona_key)
    if persona is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_dev_persona"},
        )
    try:
        user = db.query(User).filter(User.id == persona.id, User.is_active.is_(True)).first()
    except SQLAlchemyError:
        logger.exception("Failed to resolve development persona %s", persona.key)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "development_persona_unavailable"},
        )
    return _resolve_user_principal(db, user)


def charge_to_principal(request: Request, principal: Principal) -> Principal:
    """Key this request's shared rate budget to the principal rather than its credential."""
    if principal.registered:
        request.state.budget_identity = budget_identity(principal.id)
    return principal


def delegated_principal(request: Request) -> Principal | None:
    """Return the principal the route-aware delegated guard resolved for this request."""
    return getattr(request.state, "delegated_principal", None)


def _resolve_disabled_principal(db: Session, request: Request) -> Principal:
    """Resolve the development identity for ``AUTH_MODE=disabled``.

    Raises:
        RuntimeError: If reached outside ``ENV=development``, so a change to
            ``get_auth_mode`` cannot make production trust whoever reaches it.
    """
    if os.getenv("ENV", "production") != "development":
        raise RuntimeError(
            "AUTH_MODE=disabled principal resolution was reached outside ENV=development"
        )
    if not dev_persona_selection_enabled():
        return _build_dev_principal()
    return _resolve_dev_persona(db, request)


def _build_legacy_api_key_principal(api_key_hash: str) -> Principal:
    """Return the synthetic principal used when no DB principal is registered."""
    return Principal(
        id=uuid5(NAMESPACE_URL, f"legacy-api-key:{api_key_hash}"),
        display_name=f"api_key:{api_key_hash[:12]}",
        principal_type="service",
        roles=[],
        registered=False,
    )


def _request_client_host(request: Request) -> str:
    """Return the client host string used in auth logs."""
    return request.client.host if request.client else "unknown"


def _resolve_service_principal(
    db: Session,
    api_key_hash: str,
) -> Principal:
    """Resolve a DB-backed service principal or fall back to the legacy form."""
    try:
        service_principal = (
            db.query(ServicePrincipal).filter(ServicePrincipal.api_key_hash == api_key_hash).first()
        )
    except SQLAlchemyError:
        logger.exception(
            "Failed to resolve service principal for API key hash prefix %s",
            api_key_hash[:12],
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None

    if service_principal is None:
        logger.info(
            "No DB record for API key hash prefix %s; using legacy principal",
            api_key_hash[:12],
        )
        return _build_legacy_api_key_principal(api_key_hash)
    if not service_principal.is_active:
        raise InactiveServicePrincipalError(f"Service principal {service_principal.id} is inactive")

    try:
        role_rows = (
            db.query(Role.name)
            .join(
                ServicePrincipalRole,
                ServicePrincipalRole.role_id == Role.id,
            )
            .filter(ServicePrincipalRole.service_principal_id == service_principal.id)
            .order_by(Role.name)
            .all()
        )
    except SQLAlchemyError:
        logger.exception(
            "Failed to resolve roles for service principal %s",
            service_principal.id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None

    roles = [role_name for (role_name,) in role_rows]
    return Principal.from_service_principal(service_principal, roles)


def _resolve_api_key_principal(db: Session, api_key: str) -> Principal:
    """Resolve a principal for a validated API key."""
    api_key_hash = _hash_api_key(api_key)
    principal = _resolve_service_principal(db, api_key_hash)
    principal.credential_type = "api_key"
    principal.api_key_hash = api_key_hash
    return principal


def _resolve_user_principal(db: Session, user: User) -> Principal:
    """Resolve a persisted human principal and its platform roles."""
    try:
        role_rows = (
            db.query(Role.name)
            .join(UserRole, UserRole.role_id == Role.id)
            .filter(UserRole.user_id == user.id)
            .order_by(Role.name)
            .all()
        )
    except SQLAlchemyError:
        logger.exception("Failed to resolve roles for user %s", user.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    return Principal.from_user(user, [role_name for (role_name,) in role_rows])


def _parse_workspace_id(raw_workspace_id: str | None) -> UUID | None:
    """Parse the workspace selector with the locked malformed-input status."""
    if raw_workspace_id is None:
        return None
    try:
        return UUID(raw_workspace_id)
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_workspace_id"},
        ) from None


def _load_workspace_access(db: Session, principal: Principal) -> list[WorkspaceAccess]:
    """Load only active memberships in active workspaces for a principal."""
    if not principal.registered:
        return []
    principal_filter = (
        WorkspaceMembership.user_id == principal.id
        if principal.principal_type == "user"
        else WorkspaceMembership.service_principal_id == principal.id
    )
    try:
        rows = (
            db.query(Workspace, Role.name)
            .join(
                WorkspaceMembership,
                WorkspaceMembership.workspace_id == Workspace.id,
            )
            .join(Role, Role.id == WorkspaceMembership.role_id)
            .filter(
                principal_filter,
                WorkspaceMembership.is_active.is_(True),
                Workspace.status == "active",
            )
            .order_by(Workspace.name, Workspace.id)
            .all()
        )
    except SQLAlchemyError:
        logger.exception("Failed to resolve workspace memberships for %s", principal.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=AUTH_SERVICE_UNAVAILABLE_DETAIL,
        ) from None
    return [
        WorkspaceAccess(
            id=workspace.id,
            slug=workspace.slug,
            name=workspace.name,
            role=role_name,
        )
        for workspace, role_name in rows
    ]


def _delegated_workspace(principal: Principal, active: WorkspaceAccess) -> WorkspaceAccess:
    """Confine a delegated request to the credential's workspace and role ceiling.

    The credential never resolves a selection: a bearer with several memberships and no
    ``X-Workspace-ID`` still gets ``workspace_context_required`` rather than this one.
    """
    from app.core.authorization import WORKSPACE_ROLE_LEVEL

    grant = principal.delegated
    if grant.workspace_id != active.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "workspace_not_found"},
        )
    ceiling = min(
        WORKSPACE_ROLE_LEVEL.get(active.role, -1),
        WORKSPACE_ROLE_LEVEL[grant.role_ceiling],
    )
    if ceiling < 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "workspace_not_found"},
        )
    clamped = next(role for role, level in WORKSPACE_ROLE_LEVEL.items() if level == ceiling)
    return active.model_copy(update={"role": clamped})


def resolve_workspace_context(
    db: Session,
    principal: Principal,
    raw_workspace_id: str | None,
) -> Principal:
    """Attach validated workspace choices and the active request context."""
    selected_id = _parse_workspace_id(raw_workspace_id)
    workspaces = _load_workspace_access(db, principal)
    by_id = {workspace.id: workspace for workspace in workspaces}

    if selected_id is not None and selected_id not in by_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "workspace_not_found"},
        )

    active_workspace = by_id.get(selected_id) if selected_id else None
    context_required = False
    if selected_id is None:
        if len(workspaces) == 1:
            active_workspace = workspaces[0]
        elif len(workspaces) > 1:
            context_required = True

    if principal.delegated is not None and active_workspace is not None:
        active_workspace = _delegated_workspace(principal, active_workspace)

    return principal.model_copy(
        update={
            "workspaces": workspaces,
            "active_workspace": active_workspace,
            "context_required": context_required,
        }
    )


def require_auth(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> Principal:
    """Dependency that requires an authenticated principal.

    Returns:
        The authenticated principal.

    Raises:
        HTTPException: 401 if authentication fails.
    """
    delegated = delegated_principal(request)
    if delegated is not None:
        return delegated

    auth_mode = get_auth_mode()

    if auth_mode == AuthMode.DISABLED:
        return charge_to_principal(request, _resolve_disabled_principal(db, request))

    if auth_mode == AuthMode.API_KEY:
        api_key = _extract_api_key(x_api_key, authorization)
        if not api_key:
            logger.warning(
                "Authentication failed: missing API key from %s",
                _request_client_host(request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing API key",
                headers={"WWW-Authenticate": "X-API-Key"},
            )

        if not _verify_api_key(api_key):
            logger.warning(
                "Authentication failed: invalid API key from %s",
                _request_client_host(request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key",
                headers={"WWW-Authenticate": "X-API-Key"},
            )

        try:
            return charge_to_principal(request, _resolve_api_key_principal(db, api_key))
        except InactiveServicePrincipalError:
            logger.warning(
                "Authentication failed: inactive service principal from %s",
                _request_client_host(request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=PRINCIPAL_DEACTIVATED_DETAIL,
                headers={"WWW-Authenticate": "X-API-Key"},
            ) from None

    if auth_mode == AuthMode.JWT:
        token = _extract_access_token(request, authorization)
        if not token:
            logger.warning(
                "Authentication failed: missing session token from %s",
                _request_client_host(request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=MISSING_SESSION_TOKEN_DETAIL,
                headers=JWT_CHALLENGE,
            )
        try:
            claims = decode_token(token, TokenType.ACCESS)
        except InvalidToken as exc:
            logger.warning(
                "Authentication failed: unusable session token from %s (%s)",
                _request_client_host(request),
                exc,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=INVALID_SESSION_TOKEN_DETAIL,
                headers=JWT_CHALLENGE,
            ) from None

        try:
            user = _load_token_user(db, claims.subject)
        except InactiveUserError:
            logger.warning(
                "Authentication failed: deactivated user %s from %s",
                claims.subject,
                _request_client_host(request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=PRINCIPAL_DEACTIVATED_DETAIL,
                headers=JWT_CHALLENGE,
            ) from None
        if user is None:
            logger.warning(
                "Authentication failed: session token names unknown user %s from %s",
                claims.subject,
                _request_client_host(request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=INVALID_SESSION_TOKEN_DETAIL,
                headers=JWT_CHALLENGE,
            )
        principal = _resolve_user_principal(db, user)
        principal.credential_type = "session"
        principal.session_id = claims.session_id
        principal.credential_expires_at = claims.expires_at
        return charge_to_principal(request, principal)

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"Unknown auth mode: {auth_mode}",
    )


def get_current_actor(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> Principal:
    """Get current principal, returning anonymous for missing or invalid credentials."""
    delegated = delegated_principal(request)
    if delegated is not None:
        return delegated

    auth_mode = get_auth_mode()

    if auth_mode == AuthMode.DISABLED:
        return charge_to_principal(request, _resolve_disabled_principal(db, request))

    if auth_mode == AuthMode.API_KEY:
        api_key = _extract_api_key(x_api_key, authorization)
        if api_key:
            if not _verify_api_key(api_key):
                logger.warning(
                    "Authentication downgraded to anonymous: invalid API key from %s",
                    _request_client_host(request),
                )
                return _build_anonymous_principal()
            try:
                return charge_to_principal(request, _resolve_api_key_principal(db, api_key))
            except InactiveServicePrincipalError:
                logger.warning(
                    "Authentication failed: inactive service principal from %s",
                    _request_client_host(request),
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=PRINCIPAL_DEACTIVATED_DETAIL,
                    headers={"WWW-Authenticate": "X-API-Key"},
                ) from None

    if auth_mode == AuthMode.JWT:
        token = _extract_access_token(request, authorization)
        if token:
            try:
                claims = decode_token(token, TokenType.ACCESS)
            except InvalidToken as exc:
                logger.warning(
                    "Authentication downgraded to anonymous: unusable session token "
                    "from %s (%s)",
                    _request_client_host(request),
                    exc,
                )
                return _build_anonymous_principal()
            try:
                user = _load_token_user(db, claims.subject)
            except InactiveUserError:
                logger.warning(
                    "Authentication failed: deactivated user %s from %s",
                    claims.subject,
                    _request_client_host(request),
                )
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=PRINCIPAL_DEACTIVATED_DETAIL,
                    headers=JWT_CHALLENGE,
                ) from None
            if user is not None:
                principal = _resolve_user_principal(db, user)
                principal.credential_type = "session"
                principal.session_id = claims.session_id
                principal.credential_expires_at = claims.expires_at
                return charge_to_principal(request, principal)
            logger.warning(
                "Authentication downgraded to anonymous: session token names unknown "
                "user %s from %s",
                claims.subject,
                _request_client_host(request),
            )

    return _build_anonymous_principal()


def get_principal_context(
    x_workspace_id: str | None = Header(None, alias="X-Workspace-ID"),
    principal: Principal = Depends(require_auth),
    db: Session = Depends(get_db),
) -> Principal:
    """Return an authenticated principal with validated workspace context."""
    return resolve_workspace_context(db, principal, x_workspace_id)
