"""Environment-supplied adapter settings: origin, workspace, and the one delegated credential."""

from __future__ import annotations

import re
from collections.abc import Mapping, MutableMapping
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


class CredentialUnusable(Exception):
    """The API has already rejected the credential, so it is never presented again."""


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


class DelegatedCredential:
    """The one ``fp_`` secret the adapter presents, held here alone.

    The first ``401 invalid_token`` discards it for the life of the process: a rejected
    secret is never sent again, and every later call fails locally.
    """

    def __init__(self, secret: str) -> None:
        """Keep a delegated secret, refusing anything that is not one.

        Raises:
            AdapterConfigurationError: The value is not an ``fp_`` delegated secret (a
                session cookie or JWT is refused here, before any request is built).
        """
        if DELEGATED_SECRET_PATTERN.match(secret) is None:
            raise AdapterConfigurationError(
                f"{API_TOKEN} is not a delegated credential "
                "(expected fp_ followed by 43 characters)"
            )
        self._secret: str | None = secret

    @classmethod
    def from_environment(cls, environ: MutableMapping[str, str]) -> DelegatedCredential:
        """Take the secret out of the environment, so this object is its only holder.

        Raises:
            AdapterConfigurationError: The variable is missing or is not a delegated secret.
        """
        raw = environ.pop(API_TOKEN, "").strip()
        if not raw:
            raise AdapterConfigurationError(f"missing environment: {API_TOKEN}")
        return cls(raw)

    @property
    def usable(self) -> bool:
        """Return whether the secret is still held."""
        return self._secret is not None

    def authorization(self) -> str:
        """Return the ``Authorization`` header value.

        Raises:
            CredentialUnusable: The secret was discarded after the API rejected it.
        """
        if self._secret is None:
            raise CredentialUnusable
        return f"Bearer {self._secret}"

    def discard(self) -> None:
        """Forget the secret for good."""
        self._secret = None

    def __repr__(self) -> str:
        """Name the holder's state, never the secret."""
        return f"DelegatedCredential({'held' if self.usable else 'discarded'})"


@dataclass(frozen=True)
class AdapterSettings:
    """Where the adapter talks and for which workspace; never the secret itself."""

    api_origin: str
    workspace_id: UUID
    app_origin: str
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    @classmethod
    def from_environment(cls, environ: Mapping[str, str]) -> AdapterSettings:
        """Read the origins, workspace and timeout.

        Raises:
            AdapterConfigurationError: A required variable is missing, an origin is not a
                bare origin, the workspace is not a UUID, or the timeout is not positive.
        """
        missing = [name for name in (API_ORIGIN, WORKSPACE_ID) if not environ.get(name)]
        if missing:
            raise AdapterConfigurationError(f"missing environment: {', '.join(missing)}")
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
            workspace_id=workspace_id,
            app_origin=app_origin,
            timeout_seconds=timeout_seconds,
        )

    def board_link(self, board_id: UUID) -> str:
        """Return the human deep link to one draft board on the configured app origin."""
        return f"{self.app_origin}/boards/{board_id}"
