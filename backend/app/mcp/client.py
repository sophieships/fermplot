"""The thin HTTP layer: one method per API operation, every request carrying the credential.

Every operation the adapter can ever issue is a ``Route`` below, so a route rename at
integration is one edit and a reviewer can read the adapter's entire reach in one place.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx2 as httpx

from app.kernel.wire import (
    IDEMPOTENCY_KEY_HEADER,
    RECEIPT_ID_HEADER,
    REPLAYED_HEADER,
    WORKSPACE_ID_HEADER,
)
from app.mcp.settings import AdapterSettings, DelegatedCredential


@dataclass(frozen=True)
class Route:
    """One API operation, its path template and the delegated scopes it needs."""

    method: str
    path: str
    scopes: tuple[str, ...]

    @property
    def operation(self) -> str:
        """Return the ``METHOD path`` key the delegated policy inventory uses."""
        return f"{self.method} {self.path}"


CAPABILITIES = Route("GET", "/api/capabilities", ())
EXPERIMENTS = Route("GET", "/api/experiments", ("experiments:read",))
RUNS = Route("GET", "/api/runs", ("data:read",))
TEMPLATES = Route("GET", "/api/templates", ("templates:read",))
QUERY_ESTIMATE = Route("POST", "/api/scientific-queries/estimate", ("data:read",))
QUERY = Route("POST", "/api/scientific-queries", ("data:read",))
TEMPLATE_PREVIEW = Route("POST", "/api/templates/{key}/preview", ("templates:read",))
TEMPLATE_INSTANTIATE = Route(
    "POST", "/api/templates/{key}/instantiate", ("templates:read", "artifacts:draft")
)
BOARD = Route("GET", "/api/boards/{board_id}", ("artifacts:read",))
ARTIFACTS = Route("GET", "/api/artifacts", ("artifacts:read",))
ARTIFACT = Route("GET", "/api/artifacts/{artifact_id}", ("artifacts:read",))
MATERIALIZATION = Route(
    "GET", "/api/artifact-materializations/{materialization_id}", ("artifacts:read",)
)
ARTIFACT_PREVIEW = Route("POST", "/api/artifacts/preview", ("artifacts:draft",))
ARTIFACT_CREATE = Route("POST", "/api/artifacts", ("artifacts:draft",))
BOARD_CREATE = Route("POST", "/api/boards", ("artifacts:draft",))
EXPERIMENT_CREATE = Route("POST", "/api/experiments", ("experiments:draft",))
DESIGN_PARTS = ("factors", "design-units", "conditions", "responses")
DESIGN_READS: dict[str, Route] = {
    part: Route("GET", f"/api/experiments/{{experiment_id}}/{part}", ("experiments:read",))
    for part in DESIGN_PARTS
}
DESIGN_EDITS: dict[str, Route] = {
    part: Route("PUT", f"/api/experiments/{{experiment_id}}/{part}", ("experiments:draft",))
    for part in DESIGN_PARTS
}

ROUTES: tuple[Route, ...] = (
    CAPABILITIES,
    EXPERIMENTS,
    RUNS,
    TEMPLATES,
    QUERY_ESTIMATE,
    QUERY,
    TEMPLATE_PREVIEW,
    TEMPLATE_INSTANTIATE,
    BOARD,
    ARTIFACTS,
    ARTIFACT,
    MATERIALIZATION,
    ARTIFACT_PREVIEW,
    ARTIFACT_CREATE,
    BOARD_CREATE,
    EXPERIMENT_CREATE,
    *DESIGN_READS.values(),
    *DESIGN_EDITS.values(),
)


def http_client(settings: AdapterSettings) -> httpx.Client:
    """Return the client for the configured origin, ignoring the process environment.

    No redirect is followed and no proxy or certificate bundle is read from the
    environment, so only the origin in the settings decides where a request goes.
    """
    return httpx.Client(
        base_url=settings.api_origin,
        timeout=settings.timeout_seconds,
        follow_redirects=False,
        trust_env=False,
    )


class ApiRefusal(Exception):
    """The API answered with a refusal; ``detail`` is its own safe diagnostic shape."""

    def __init__(self, status_code: int, detail: Any) -> None:
        self.status_code = status_code
        self.detail = detail
        self.code = detail["code"] if isinstance(detail, dict) and "code" in detail else None
        super().__init__(f"{status_code} {self.code or 'refused'}")


class ApiUnreachable(Exception):
    """No response arrived, so the outcome of the request is unknown."""


@dataclass(frozen=True)
class ApiResponse:
    """One successful response body and the headers the tools read."""

    status_code: int
    body: Any
    receipt_id: str | None
    replayed: bool


class FermplotApi:
    """Sends exactly the routes above with the delegated credential and nothing else.

    The client never sends a cookie, never follows a redirect and never fetches a URL a
    response named: every request is built from a ``Route`` and the configured origin.
    The first ``401 invalid_token`` discards the credential, so no later call sends it.
    """

    def __init__(
        self, client: httpx.Client, settings: AdapterSettings, credential: DelegatedCredential
    ) -> None:
        self._client = client
        self._settings = settings
        self._credential = credential

    def _send(
        self,
        route: Route,
        *,
        path: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> ApiResponse:
        """Send one route and return its response.

        Raises:
            CredentialUnusable: The credential was discarded after an earlier 401; no
                request is built.
            ApiUnreachable: No response arrived or a successful response was not JSON.
            ApiRefusal: The API answered outside 2xx.
        """
        authorization = self._credential.authorization()
        request = self._client.build_request(
            route.method,
            route.path.format(**(path or {})),
            params=params,
            content=json.dumps(body, ensure_ascii=False).encode() if body is not None else None,
            headers={
                "Authorization": authorization,
                WORKSPACE_ID_HEADER: str(self._settings.workspace_id),
                "Accept": "application/json",
                **({"Content-Type": "application/json"} if body is not None else {}),
                **(headers or {}),
            },
        )
        # httpx replays a cookie jar it filled from a Set-Cookie; a delegated session has none.
        request.headers.pop("cookie", None)
        try:
            response = self._client.send(request, follow_redirects=False)
        except httpx.TransportError as exc:
            raise ApiUnreachable(str(exc)) from exc
        try:
            payload = response.json()
        except ValueError as exc:
            detail = f"{response.text[:200]} (not JSON: {exc})"
            if not 200 <= response.status_code < 300:
                raise ApiRefusal(response.status_code, detail) from exc
            raise ApiUnreachable(f"HTTP {response.status_code}: {detail}") from exc
        if not 200 <= response.status_code < 300:
            detail = payload.get("detail") if isinstance(payload, dict) else None
            refusal = ApiRefusal(response.status_code, detail)
            if response.status_code == 401 and refusal.code == "invalid_token":
                self._credential.discard()
            raise refusal
        return ApiResponse(
            status_code=response.status_code,
            body=payload,
            receipt_id=response.headers.get(RECEIPT_ID_HEADER),
            replayed=response.headers.get(REPLAYED_HEADER) == "true",
        )

    def capabilities(self) -> ApiResponse:
        """Read the live capability projection for this credential."""
        return self._send(CAPABILITIES)

    def experiments(self, params: dict[str, Any]) -> ApiResponse:
        """List workspace studies under the given discovery filters."""
        return self._send(EXPERIMENTS, params=params)

    def runs(self, params: dict[str, Any]) -> ApiResponse:
        """List workspace runs under the given discovery filters."""
        return self._send(RUNS, params=params)

    def templates(self) -> ApiResponse:
        """List the immutable code-owned starter templates."""
        return self._send(TEMPLATES)

    def estimate_query(self, query: dict[str, Any]) -> ApiResponse:
        """Estimate a typed query without extracting observations."""
        return self._send(QUERY_ESTIMATE, body=query)

    def run_query(self, query: dict[str, Any]) -> ApiResponse:
        """Run one typed query under the shared interactive budgets."""
        return self._send(QUERY, body=query)

    def preview_template(self, key: str, bindings: dict[str, Any]) -> ApiResponse:
        """Prepare a template under complete bindings without writing any row."""
        return self._send(TEMPLATE_PREVIEW, path={"key": key}, body={"bindings": bindings})

    def instantiate_template(
        self, key: str, bindings: dict[str, Any], *, idempotency_key: str
    ) -> ApiResponse:
        """Publish the whole template board under one idempotency key."""
        return self._send(
            TEMPLATE_INSTANTIATE,
            path={"key": key},
            body={"bindings": bindings},
            headers={IDEMPOTENCY_KEY_HEADER: idempotency_key},
        )

    def board(self, board_id: UUID) -> ApiResponse:
        """Read one board with its items, attribution and citation state."""
        return self._send(BOARD, path={"board_id": str(board_id)})

    def create_board(self, board: dict[str, Any], *, idempotency_key: str) -> ApiResponse:
        """Create one draft board with its items under one idempotency key."""
        return self._send(
            BOARD_CREATE, body=board, headers={IDEMPOTENCY_KEY_HEADER: idempotency_key}
        )

    def artifacts(self, params: dict[str, Any]) -> ApiResponse:
        """List workspace artifacts newest first under the given filters."""
        return self._send(ARTIFACTS, params=params)

    def artifact(self, artifact_id: UUID) -> ApiResponse:
        """Read one artifact with its head definition and head evidence."""
        return self._send(ARTIFACT, path={"artifact_id": str(artifact_id)})

    def materialization(self, materialization_id: UUID) -> ApiResponse:
        """Read one saved materialization exactly as it was captured."""
        return self._send(MATERIALIZATION, path={"materialization_id": str(materialization_id)})

    def preview_artifact(self, spec: dict[str, Any]) -> ApiResponse:
        """Prepare an unsaved artifact definition without writing any row."""
        return self._send(ARTIFACT_PREVIEW, body={"spec": spec})

    def create_artifact(self, spec: dict[str, Any], *, idempotency_key: str) -> ApiResponse:
        """Create one artifact and its first evidence, prepared inline, under one key."""
        return self._send(
            ARTIFACT_CREATE,
            body={"spec": spec, "preparation": "inline"},
            headers={IDEMPOTENCY_KEY_HEADER: idempotency_key},
        )

    def create_experiment(self, study: dict[str, Any], *, idempotency_key: str) -> ApiResponse:
        """Create one planned study under one idempotency key."""
        return self._send(
            EXPERIMENT_CREATE, body=study, headers={IDEMPOTENCY_KEY_HEADER: idempotency_key}
        )

    def study_design(self, part: str, experiment_id: UUID, params: dict[str, Any]) -> ApiResponse:
        """Read one page of one part of a study's authored design."""
        return self._send(
            DESIGN_READS[part], path={"experiment_id": str(experiment_id)}, params=params
        )

    def edit_study_design(
        self,
        part: str,
        experiment_id: UUID,
        batch: dict[str, Any],
        *,
        if_match: str,
        idempotency_key: str,
    ) -> ApiResponse:
        """Apply one atomic batch to one part of a study at the revision ``if_match`` names."""
        return self._send(
            DESIGN_EDITS[part],
            path={"experiment_id": str(experiment_id)},
            body=batch,
            headers={IDEMPOTENCY_KEY_HEADER: idempotency_key, "If-Match": if_match},
        )
