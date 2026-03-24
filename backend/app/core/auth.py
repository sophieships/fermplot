"""Authentication dependencies with principal resolution support."""

import hashlib
import hmac
import logging
import os
from enum import Enum
from typing import Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from app.db.database import get_db
from app.models.domain import Role, ServicePrincipal, ServicePrincipalRole
from app.schemas.auth import Principal

logger = logging.getLogger(__name__)

DEV_PRINCIPAL_ID = UUID("00000000-0000-0000-0000-000000000000")
ANONYMOUS_PRINCIPAL_ID = UUID("00000000-0000-0000-0000-000000000001")
AUTH_SERVICE_UNAVAILABLE_DETAIL = "Authentication service temporarily unavailable"
PRINCIPAL_DEACTIVATED_DETAIL = "Principal deactivated"


class AuthMode(str, Enum):
    """Supported authentication modes."""

    API_KEY = "api_key"
    JWT = "jwt"  # Future
    DISABLED = "disabled"


class InactiveServicePrincipalError(Exception):
    """Raised when a matched service principal has been deactivated."""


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
        raise RuntimeError(
            f"Invalid AUTH_MODE={mode!r}. Valid values: {valid_modes}."
        ) from exc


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


def _build_dev_principal() -> Principal:
    """Return the fixed development principal for disabled auth mode."""
    return Principal(
        id=DEV_PRINCIPAL_ID,
        display_name="dev",
        principal_type="service",
        roles=["admin"],
    )


def _build_anonymous_principal() -> Principal:
    """Return the fixed anonymous principal for unauthenticated requests."""
    return Principal(
        id=ANONYMOUS_PRINCIPAL_ID,
        display_name="anonymous",
        principal_type="service",
        roles=[],
    )


def _build_legacy_api_key_principal(api_key_hash: str) -> Principal:
    """Return the synthetic principal used when no DB principal is registered."""
    return Principal(
        id=uuid5(NAMESPACE_URL, f"legacy-api-key:{api_key_hash}"),
        display_name=f"api_key:{api_key_hash[:12]}",
        principal_type="service",
        roles=[],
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
            db.query(ServicePrincipal)
            .filter(ServicePrincipal.api_key_hash == api_key_hash)
            .first()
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
        raise InactiveServicePrincipalError(
            f"Service principal {service_principal.id} is inactive"
        )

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
    return _resolve_service_principal(db, _hash_api_key(api_key))


async def require_auth(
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
    auth_mode = get_auth_mode()

    if auth_mode == AuthMode.DISABLED:
        return _build_dev_principal()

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
            return _resolve_api_key_principal(db, api_key)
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
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="JWT authentication not yet implemented",
        )

    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"Unknown auth mode: {auth_mode}",
    )


async def get_current_actor(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> Principal:
    """Get current principal, returning anonymous for missing or invalid credentials."""
    auth_mode = get_auth_mode()

    if auth_mode == AuthMode.DISABLED:
        return _build_dev_principal()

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
                return _resolve_api_key_principal(db, api_key)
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

    return _build_anonymous_principal()
