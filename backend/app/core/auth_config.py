"""Authentication modes configured by the environment."""

import os
from enum import Enum
from urllib.parse import urlsplit

PRIVACY_NOTICE_URL_ENV = "PRIVACY_NOTICE_URL"


class AuthMode(str, Enum):
    """Supported authentication modes."""

    JWT = "jwt"
    DISABLED = "disabled"


def get_auth_mode() -> AuthMode:
    """Get the current authentication mode from environment.

    Raises:
        RuntimeError: If AUTH_MODE=disabled when ENV is not development.
        RuntimeError: If AUTH_MODE is not one of the supported values.
    """
    mode = os.getenv("AUTH_MODE", AuthMode.JWT.value)
    env = os.getenv("ENV", "production")

    if mode == "disabled" and env != "development":
        raise RuntimeError("AUTH_MODE=disabled only allowed when ENV=development")

    try:
        return AuthMode(mode)
    except ValueError as exc:
        valid_modes = ", ".join(auth_mode.value for auth_mode in AuthMode)
        raise RuntimeError(f"Invalid AUTH_MODE={mode!r}. Valid values: {valid_modes}.") from exc


def privacy_notice_url() -> str | None:
    """Return the address of the operator's privacy notice, or None when none is set.

    Raises:
        RuntimeError: If PRIVACY_NOTICE_URL is set but is not an absolute http or https URL.
    """
    value = os.getenv(PRIVACY_NOTICE_URL_ENV, "").strip()
    if not value:
        return None
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise RuntimeError(
            f"Invalid {PRIVACY_NOTICE_URL_ENV}={value!r}. Give an absolute http or https URL."
        )
    return value
