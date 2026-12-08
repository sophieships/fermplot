"""The authentication mode and the shared API key, as the environment configures them."""

import hmac
import logging
import os
from enum import Enum

from app.core.digests import sha256_hex

logger = logging.getLogger(__name__)


class AuthMode(str, Enum):
    """Supported authentication modes."""

    API_KEY = "api_key"
    JWT = "jwt"
    DISABLED = "disabled"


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


def extract_api_key(x_api_key: str | None, authorization: str | None) -> str | None:
    """Extract an API key from either the dedicated header or Bearer auth."""
    if x_api_key not in (None, ""):
        return x_api_key
    if authorization is not None and authorization.startswith("Bearer "):
        return authorization[7:]
    return None


def verify_api_key(api_key: str) -> bool:
    """Verify API key against stored hash."""
    expected_hash = os.getenv("API_KEY_HASH")
    if expected_hash is None or expected_hash == "":
        if os.getenv("AUTH_MODE", AuthMode.API_KEY.value) == AuthMode.API_KEY.value:
            logger.error(
                "API_KEY_HASH is not configured while AUTH_MODE=api_key; "
                "rejecting API key authentication"
            )
        return False

    key_hash = sha256_hex(api_key.encode())
    return hmac.compare_digest(key_hash, expected_hash)
