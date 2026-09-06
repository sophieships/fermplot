"""Environment-supplied adapter settings: origin, delegated credential and workspace."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import UUID

API_ORIGIN = "FERMPLOT_API_ORIGIN"
API_TOKEN = "FERMPLOT_API_TOKEN"
WORKSPACE_ID = "FERMPLOT_WORKSPACE_ID"
APP_ORIGIN = "FERMPLOT_APP_ORIGIN"
TIMEOUT_SECONDS = "FERMPLOT_API_TIMEOUT_SECONDS"
DEFAULT_TIMEOUT_SECONDS = 60.0
DELEGATED_SECRET_PATTERN = re.compile(r"^fp_[A-Za-z0-9_-]{43}$")


class AdapterConfigurationError(Exception):
    """The environment does not describe one usable delegated session."""


def _origin(name: str, raw: str) -> str:
    parts = urlsplit(raw)
    if (
        parts.scheme not in ("http", "https")
        or not parts.netloc
        or parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise AdapterConfigurationError(
            f"{name} must be an http(s) origin with no path, query or credentials"
        )
    return f"{parts.scheme}://{parts.netloc}"


@dataclass(frozen=True)
class AdapterSettings:
    """Everything the adapter knows about where it talks and on whose behalf."""

    api_origin: str
    credential: str
    workspace_id: UUID
    app_origin: str
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> AdapterSettings:
        """Read the adapter settings, refusing anything that is not a delegated secret.

        Raises:
            AdapterConfigurationError: A required variable is missing, the origin is not a
                bare origin, the workspace is not a UUID, or the token is not an ``fp_``
                delegated secret (a session cookie or JWT is refused here, before any
                request is built).
        """
        missing = [name for name in (API_ORIGIN, API_TOKEN, WORKSPACE_ID) if not environ.get(name)]
        if missing:
            raise AdapterConfigurationError(f"missing environment: {', '.join(missing)}")
        credential = environ[API_TOKEN].strip()
        if DELEGATED_SECRET_PATTERN.match(credential) is None:
            raise AdapterConfigurationError(
                f"{API_TOKEN} is not a delegated credential "
                "(expected fp_ followed by 43 characters)"
            )
        try:
            workspace_id = UUID(environ[WORKSPACE_ID].strip())
        except ValueError as exc:
            raise AdapterConfigurationError(f"{WORKSPACE_ID} must be a UUID") from exc
        api_origin = _origin(API_ORIGIN, environ[API_ORIGIN].strip())
        app_origin = (
            _origin(APP_ORIGIN, environ[APP_ORIGIN].strip())
            if environ.get(APP_ORIGIN)
            else api_origin
        )
        timeout = environ.get(TIMEOUT_SECONDS)
        try:
            timeout_seconds = float(timeout) if timeout else DEFAULT_TIMEOUT_SECONDS
        except ValueError as exc:
            raise AdapterConfigurationError(f"{TIMEOUT_SECONDS} must be a number") from exc
        if timeout_seconds <= 0:
            raise AdapterConfigurationError(f"{TIMEOUT_SECONDS} must be positive")
        return cls(
            api_origin=api_origin,
            credential=credential,
            workspace_id=workspace_id,
            app_origin=app_origin,
            timeout_seconds=timeout_seconds,
        )

    def board_link(self, board_id: UUID) -> str:
        """Return the human deep link to one draft board on the configured app origin."""
        return f"{self.app_origin}/boards/{board_id}"
