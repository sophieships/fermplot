"""Environment-supplied adapter settings: origin, workspace, and the one delegated credential."""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from app.core.env import env_float
from app.kernel.wire import DELEGATED_SECRET_PATTERN

API_ORIGIN = "FERMPLOT_API_ORIGIN"
API_TOKEN = "FERMPLOT_API_TOKEN"
WORKSPACE_ID = "FERMPLOT_WORKSPACE_ID"
APP_ORIGIN = "FERMPLOT_APP_ORIGIN"
TIMEOUT_SECONDS = "FERMPLOT_API_TIMEOUT_SECONDS"
DEFAULT_TIMEOUT_SECONDS = 60.0


class AdapterConfigurationError(Exception):
    """The environment does not describe one usable delegated session."""


class CredentialUnusable(Exception):
    """The API has already rejected the credential, so it is never presented again."""


def _origin(name: str, raw: str) -> str:
    parts = urlsplit(raw)
    if (
        parts.scheme not in ("http", "https")
        or not parts.netloc
        or parts.username is not None
        or parts.password is not None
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
        missing = [name for name in (API_ORIGIN, WORKSPACE_ID) if environ.get(name) in (None, "")]
        if missing:
            raise AdapterConfigurationError(f"missing environment: {', '.join(missing)}")
        try:
            workspace_id = UUID(environ[WORKSPACE_ID].strip())
        except ValueError as exc:
            raise AdapterConfigurationError(f"{WORKSPACE_ID} must be a UUID") from exc
        api_origin = _origin(API_ORIGIN, environ[API_ORIGIN].strip())
        app_origin = (
            _origin(APP_ORIGIN, environ[APP_ORIGIN].strip())
            if environ.get(APP_ORIGIN) not in (None, "")
            else api_origin
        )
        timeout_seconds = env_float(
            TIMEOUT_SECONDS,
            default=DEFAULT_TIMEOUT_SECONDS,
            minimum=0,
            blank="default",
            environ=environ,
            error=AdapterConfigurationError,
            below_minimum="must be positive",
        )
        return cls(
            api_origin=api_origin,
            workspace_id=workspace_id,
            app_origin=app_origin,
            timeout_seconds=timeout_seconds,
        )

    def board_link(self, board_id: UUID) -> str:
        """Return the human deep link to one draft board on the configured app origin."""
        return f"{self.app_origin}/boards/{board_id}"

    def study_link(self, experiment_id: UUID) -> str:
        """Return the human deep link to one study on the configured app origin."""
        return f"{self.app_origin}/experiments/{experiment_id}"

    def compare_link(self, run_ids: Sequence[UUID], metric_codes: Sequence[str]) -> str:
        """Return the human Compare link for a run cohort and, optionally, its metrics."""
        params = {"runs": ",".join(str(run_id) for run_id in run_ids)}
        if metric_codes:
            params["metrics"] = ",".join(metric_codes)
        return f"{self.app_origin}/analytics/compare?{urlencode(params)}"
