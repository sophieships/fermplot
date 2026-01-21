"""Authentication middleware with AUTH_MODE support."""

import hashlib
import hmac
import logging
import os
from enum import Enum
from typing import Optional

from fastapi import Header, HTTPException, Request, status

logger = logging.getLogger(__name__)


class AuthMode(str, Enum):
    """Supported authentication modes."""

    API_KEY = "api_key"
    JWT = "jwt"  # Future
    DISABLED = "disabled"


def get_auth_mode() -> AuthMode:
    """Get the current authentication mode from environment.

    Raises:
        RuntimeError: If AUTH_MODE=disabled when ENV is not development.
    """
    mode = os.getenv("AUTH_MODE", "api_key")
    env = os.getenv("ENV", "production")

    if mode == "disabled" and env != "development":
        raise RuntimeError("AUTH_MODE=disabled only allowed when ENV=development")

    return AuthMode(mode)


def _verify_api_key(api_key: str) -> bool:
    """Verify API key against stored hash."""
    expected_hash = os.getenv("API_KEY_HASH")
    if not expected_hash:
        dev_key = os.getenv("DEV_API_KEY")
        if dev_key:
            return hmac.compare_digest(api_key, dev_key)
        return False

    key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    return hmac.compare_digest(key_hash, expected_hash)


async def require_auth(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    authorization: Optional[str] = Header(None),
) -> str:
    """Dependency that requires authentication for mutating endpoints.

    Returns:
        The authenticated actor identifier.

    Raises:
        HTTPException: 401 if authentication fails.
    """
    auth_mode = get_auth_mode()

    if auth_mode == AuthMode.DISABLED:
        return "anonymous"

    if auth_mode == AuthMode.API_KEY:
        api_key = x_api_key
        if not api_key and authorization and authorization.startswith("Bearer "):
            api_key = authorization[7:]

        if not api_key:
            logger.warning(
                "Authentication failed: missing API key from %s",
                request.client.host if request.client else "unknown",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing API key",
                headers={"WWW-Authenticate": "X-API-Key"},
            )

        if not _verify_api_key(api_key):
            logger.warning(
                "Authentication failed: invalid API key (prefix: %s...) from %s",
                api_key[:4] if len(api_key) >= 4 else "****",
                request.client.host if request.client else "unknown",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid API key",
                headers={"WWW-Authenticate": "X-API-Key"},
            )

        return f"api_key:{api_key[:8]}..."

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
) -> str:
    """Get current actor identifier, returning 'anonymous' if not authenticated.

    Unlike require_auth, this does not raise exceptions for missing auth.
    """
    auth_mode = get_auth_mode()

    if auth_mode == AuthMode.DISABLED:
        return "anonymous"

    if auth_mode == AuthMode.API_KEY:
        api_key = x_api_key
        if not api_key and authorization and authorization.startswith("Bearer "):
            api_key = authorization[7:]

        if api_key and _verify_api_key(api_key):
            return f"api_key:{api_key[:8]}..."

    return "anonymous"
