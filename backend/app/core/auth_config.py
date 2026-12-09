"""Authentication modes configured by the environment."""

import os
from enum import Enum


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
