"""Route-aware delegated policy: the runtime inventory and the dispatch guard."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import Request
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.routing import Match
from starlette.types import Scope

from app.core.auth import (
    _parse_workspace_id,
    _resolve_user_principal,
    charge_to_principal,
)
from app.core.delegated_credentials import (
    InvalidDelegatedCredential,
    assert_credential_undisturbed,
    authority_busy_error,
    bound_credential_session,
    invalid_token_error,
    last_use_due,
    looks_delegated,
    record_last_use,
    resolve_delegated_grant,
)
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.roles import WORKSPACE_ROLES
from app.kernel.wire import NO_STORE, WORKSPACE_ID_HEADER
from app.db.database import SessionLocal, engine
from app.models.domain import Role, Workspace, WorkspaceMembership
from app.schemas.auth import DelegatedGrant, Principal

logger = logging.getLogger(__name__)

WORKSPACE_MODE = frozenset({"workspace"})
EITHER_MODE = frozenset({"workspace", "runs"})


@dataclass(frozen=True)
class DelegatedAllowance:
    """What one operation demands of a delegated credential before it may run."""

    scopes: frozenset[str]
    resource_modes: frozenset[str]


ALLOWED_OPERATIONS: dict[str, DelegatedAllowance] = {
    "GET /api/capabilities": DelegatedAllowance(frozenset(), EITHER_MODE),
    "GET /api/metrics": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/metrics/{code}": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/runs": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "GET /api/runs/{run_id}": DelegatedAllowance(frozenset({"data:read"}), EITHER_MODE),
    "POST /api/scientific-queries": DelegatedAllowance(
        frozenset({"data:read"}), EITHER_MODE
    ),
    "POST /api/scientific-queries/estimate": DelegatedAllowance(
        frozenset({"data:read"}), EITHER_MODE
    ),
    "GET /api/experiments": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/matrix": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/summary": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/factors": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/design-units": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/conditions": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "GET /api/experiments/{experiment_id}/responses": DelegatedAllowance(
        frozenset({"experiments:read"}), WORKSPACE_MODE
    ),
    "POST /api/experiments": DelegatedAllowance(frozenset({"experiments:draft"}), WORKSPACE_MODE),
    "PUT /api/experiments/{experiment_id}/factors": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "PUT /api/experiments/{experiment_id}/design-units": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "PUT /api/experiments/{experiment_id}/conditions": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "PUT /api/experiments/{experiment_id}/responses": DelegatedAllowance(
        frozenset({"experiments:draft"}), WORKSPACE_MODE
    ),
    "GET /api/templates": DelegatedAllowance(frozenset({"templates:read"}), EITHER_MODE),
    "GET /api/templates/{key}": DelegatedAllowance(frozenset({"templates:read"}), EITHER_MODE),
    "POST /api/templates/{key}/preview": DelegatedAllowance(
        frozenset({"templates:read"}), WORKSPACE_MODE
    ),
    "POST /api/templates/{key}/instantiate": DelegatedAllowance(
        frozenset({"templates:read", "artifacts:draft"}), WORKSPACE_MODE
    ),
    "GET /api/artifact-kinds": DelegatedAllowance(frozenset(), EITHER_MODE),
    "GET /api/artifacts": DelegatedAllowance(frozenset({"artifacts:read"}), WORKSPACE_MODE),
    "GET /api/artifacts/{artifact_id}": DelegatedAllowance(
        frozenset({"artifacts:read"}), WORKSPACE_MODE
    ),
    "GET /api/artifacts/{artifact_id}/versions": DelegatedAllowance(
        frozenset({"artifacts:read"}), WORKSPACE_MODE
    ),
    "GET /api/artifact-materializations/{materialization_id}": DelegatedAllowance(
        frozenset({"artifacts:read"}), WORKSPACE_MODE
    ),
    "POST /api/artifacts/preview": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
    "POST /api/artifacts": DelegatedAllowance(frozenset({"artifacts:draft"}), WORKSPACE_MODE),
    "POST /api/artifacts/{artifact_id}/versions": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
    "POST /api/artifacts/{artifact_id}/refresh": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
    "GET /api/boards": DelegatedAllowance(frozenset({"artifacts:read"}), WORKSPACE_MODE),
    "GET /api/boards/{board_id}": DelegatedAllowance(
        frozenset({"artifacts:read"}), WORKSPACE_MODE
    ),
    "POST /api/boards": DelegatedAllowance(frozenset({"artifacts:draft"}), WORKSPACE_MODE),
    "PUT /api/boards/{board_id}": DelegatedAllowance(
        frozenset({"artifacts:draft"}), WORKSPACE_MODE
    ),
}

DENIED_OPERATIONS: frozenset[str] = frozenset(
    {
        "POST /api/boards/{board_id}/publish",
        "GET /api/report-publications",
        "GET /api/report-publications/{publication_id}",
        "GET /",
        "GET /health",
        "GET /api/access-requests",
        "POST /api/access-requests/{request_id}/approve",
        "POST /api/access-requests/{request_id}/decline",
        "GET /api/activity",
        "GET /api/catalogue-status",
        "GET /api/analysis-runs",
        "GET /api/analysis-runs/{analysis_run_id}",
        "GET /api/api-tokens",
        "POST /api/api-tokens",
        "POST /api/api-tokens/{token_id}/revoke",
        "GET /api/artifact-materialization-requests",
        "GET /api/artifact-materialization-requests/{request_id}",
        "POST /api/artifact-materialization-requests/{request_id}/cancel",
        "POST /api/artifacts/{artifact_id}/archive",
        "POST /api/boards/{board_id}/archive",
        "GET /api/audit-logs",
        "GET /api/auth/demo",
        "GET /api/auth/invite",
        "GET /api/auth/me",
        "GET /api/auth/password-reset",
        "POST /api/auth/accept-invite",
        "POST /api/auth/demo",
        "POST /api/auth/forgot-password",
        "POST /api/auth/login",
        "POST /api/auth/logout",
        "POST /api/auth/password-reset",
        "POST /api/auth/refresh",
        "POST /api/auth/request-access",
        "POST /api/curation/actions/{action_id}/reverse",
        "POST /api/curation/data-sources/{data_source_id}/columns/remap-metric",
        "POST /api/curation/measurements/deviation-note",
        "POST /api/curation/measurements/mark-invalid",
        "POST /api/curation/measurements/mark-suspect",
        "POST /api/curation/measurements/restore-quality",
        "POST /api/curation/measurements/{measurement_id}/edit-value",
        "POST /api/curation/metric-mappings/{mapping_id}/remap",
        "POST /api/data-sources/{data_source_id}/channel-rules",
        "DELETE /api/data-sources/{data_source_id}/clock-alignment",
        "PUT /api/data-sources/{data_source_id}/clock-alignment",
        "GET /api/data-sources/{data_source_id}/metric-mappings",
        "GET /api/data/normalized",
        "GET /api/docs/schema",
        "GET /api/docs/schema/tables",
        "GET /api/experiments/facets",
        "GET /api/experiments/owners",
        "POST /api/experiments/move-runs",
        "PATCH /api/experiments/{experiment_id}",
        "GET /api/experiments/{experiment_id}/activity",
        "GET /api/experiments/{experiment_id}/completion-snapshots",
        "GET /api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}",
        "POST /api/experiments/{experiment_id}/duplicate",
        "GET /api/experiments/{experiment_id}/effects",
        "GET /api/experiments/{experiment_id}/export",
        "GET /api/experiments/{experiment_id}/reference-runs",
        "POST /api/experiments/{experiment_id}/reference-runs",
        "POST /api/experiments/{experiment_id}/reference-runs/{run_id}/remove",
        "GET /api/experiments/{experiment_id}/response-input-runs",
        "GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/acquisitions",
        "GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/events",
        "GET /api/experiments/{experiment_id}/response-input-runs/{run_id}/phases",
        "GET /api/experiments/{experiment_id}/response-jobs",
        "POST /api/experiments/{experiment_id}/responses/preview",
        "POST /api/experiments/{experiment_id}/responses/recompute",
        "POST /api/experiments/{experiment_id}/responses/refresh",
        "GET /api/experiments/{experiment_id}/responses/{response_id}/history",
        "GET /api/experiments/{experiment_id}/responses/{response_id}/diff",
        "POST /api/experiments/{experiment_id}/runs",
        "POST /api/experiments/{experiment_id}/runs/{run_id}/unassign",
        "POST /api/experiments/{experiment_id}/transitions",
        "GET /api/ingestions",
        "GET /api/ingestions/{job_id}",
        "POST /api/ingestions/{data_source_id}/reprocess",
        "POST /api/ingestions/{job_id}/retry",
        "PATCH /api/metric-mappings/{mapping_id}",
        "POST /api/metric-mappings/{mapping_id}/confirm",
        "GET /api/metric-types/selected",
        "GET /api/metric-types/{metric_id}/quality-rules",
        "PUT /api/metric-types/{metric_id}/quality-rules",
        "POST /api/metrics",
        "DELETE /api/metrics/{code}",
        "PUT /api/metrics/{code}",
        "GET /api/metrics/{code}/history",
        "POST /api/metrics/{code}/review",
        "POST /api/metrics/resolve",
        "GET /api/response-jobs/{job_id}",
        "POST /api/response-jobs/{job_id}/cancel",
        "GET /api/runs/facets",
        "GET /api/runs/summary",
        "POST /api/runs/compare",
        "DELETE /api/runs/{run_id}",
        "PATCH /api/runs/{run_id}",
        "GET /api/runs/{run_id}/acquisitions",
        "GET /api/runs/{run_id}/assay-results",
        "GET /api/runs/{run_id}/curation-actions",
        "GET /api/runs/{run_id}/curation-metrics",
        "GET /api/runs/{run_id}/data",
        "GET /api/runs/{run_id}/data-sources",
        "GET /api/runs/{run_id}/derived-metrics",
        "POST /api/runs/{run_id}/derived-metrics/recompute",
        "GET /api/runs/{run_id}/events",
        "POST /api/runs/{run_id}/events",
        "GET /api/runs/{run_id}/export",
        "GET /api/runs/{run_id}/growth-suggestion",
        "GET /api/runs/{run_id}/ingestions",
        "GET /api/runs/{run_id}/metric-mappings",
        "GET /api/runs/{run_id}/phases",
        "POST /api/runs/{run_id}/phases",
        "PUT /api/runs/{run_id}/phases/{phase_id}",
        "GET /api/runs/{run_id}/samples",
        "POST /api/runs/{run_id}/samples",
        "GET /api/samples/{sample_id}",
        "GET /api/samples/{sample_id}/assay-results",
        "POST /api/samples/{sample_id}/assay-results",
        "GET /api/settings",
        "GET /api/settings/timezone/default",
        "GET /api/settings/{key}",
        "PUT /api/settings/{key}",
        "GET /api/source-files",
        "POST /api/source-files",
        "GET /api/source-files/{source_file_id}",
        "DELETE /api/source-files/{source_file_id}",
        "GET /api/source-files/{source_file_id}/inspection",
        "POST /api/source-files/{source_file_id}/preview",
        "POST /api/source-files/{source_file_id}/series",
        "POST /api/source-files/{source_file_id}/split",
        "GET /api/source-file-splits/{split_id}",
        "GET /api/source-profiles",
        "POST /api/source-profiles",
        "GET /api/source-profiles/library",
        "POST /api/source-profiles/library/{entry}/import",
        "GET /api/source-profiles/{profile_id}",
        "POST /api/source-profiles/{profile_id}/revisions",
        "GET /api/source-profiles/{profile_id}/revisions/{revision_id}",
        "POST /api/source-profiles/{profile_id}/revisions/{revision_id}/approve",
        "POST /api/source-profiles/{profile_id}/revisions/{revision_id}/reject",
        "POST /api/source-profiles/{profile_id}/retire",
        "GET /api/units",
        "GET /api/units/{unit_id}",
        "PUT /api/units/{unit_id}",
        "POST /api/upload",
        "POST /api/upload/file-kind",
        "GET /api/upload/limits",
        "GET /api/users",
        "POST /api/users",
        "PATCH /api/users/{user_id}",
        "POST /api/users/{user_id}/api-tokens/{token_id}/revoke",
        "POST /api/users/{user_id}/invite",
        "POST /api/users/{user_id}/memberships",
        "DELETE /api/users/{user_id}/memberships/{workspace_id}",
        "GET /api/workspace-audit-logs",
        "POST /api/workspace-api-tokens/{token_id}/revoke",
    }
)

CLASSIFIED_OPERATIONS: frozenset[str] = frozenset(ALLOWED_OPERATIONS) | DENIED_OPERATIONS


def allowance_for(operation: str) -> DelegatedAllowance | None:
    """Return the allowance for one ``METHOD path`` operation, or ``None`` when denied."""
    return ALLOWED_OPERATIONS.get(operation)


def granted_operations(scopes: frozenset[str], resource_mode: str) -> list[str]:
    """List the operations a credential's scopes and resource mode currently reach."""
    return sorted(
        operation
        for operation, allowance in ALLOWED_OPERATIONS.items()
        if allowance.scopes <= scopes and resource_mode in allowance.resource_modes
    )


def _credential_candidates(headers) -> list[str]:
    authorization = headers.get("Authorization")
    bearer = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
    api_key = headers.get("X-API-Key")
    return [value for value in (bearer, api_key) if value is not None]


def selects_delegated_authentication(headers) -> bool:
    """Report whether either credential header presents a delegated secret."""
    return any(looks_delegated(value) for value in _credential_candidates(headers))


def presented_delegated_secret(headers) -> str:
    """Return the delegated secret these headers select.

    Raises:
        HTTPException: The shared 401 when the two credential headers disagree. A caller
            that cannot say which credential it is presenting has presented none.
    """
    candidates = _credential_candidates(headers)
    if len(candidates) == 2 and candidates[0] != candidates[1]:
        raise invalid_token_error()
    return candidates[0]


def matched_operation(scope: Scope) -> str | None:
    """Return the ``METHOD path`` the router will resolve, or ``None`` when it will not."""
    for route in scope["app"].routes:
        match, _ = route.matches(scope)
        if match is Match.FULL:
            return f"{scope['method']} {getattr(route, 'path_format', route.path)}"
    return None


def _assert_live_workspace(
    db: Session, request: Request, principal: Principal, grant: DelegatedGrant
) -> None:
    """Refuse a request the credential's workspace grant no longer supports.

    Every allowed operation runs this, including the global metric catalogue, which
    reads no workspace of its own and would otherwise never test the grant.

    Raises:
        Refusal: 404 ``workspace_not_found`` when the request selects another
            workspace, when the bearer's membership of the granted one is gone or
            inactive, when that workspace is not active, or when the live role is not
            one the ceiling can be compared against.
    """
    selected = _parse_workspace_id(request.headers.get(WORKSPACE_ID_HEADER))
    if selected is not None and selected != grant.workspace_id:
        raise Refusal(RefusalKind.NOT_FOUND, "workspace_not_found", headers=NO_STORE)
    role = (
        db.query(Role.name)
        .join(WorkspaceMembership, WorkspaceMembership.role_id == Role.id)
        .join(Workspace, Workspace.id == WorkspaceMembership.workspace_id)
        .filter(
            WorkspaceMembership.workspace_id == grant.workspace_id,
            WorkspaceMembership.user_id == principal.id,
            WorkspaceMembership.is_active.is_(True),
            Workspace.status == "active",
        )
        .scalar()
    )
    if role not in WORKSPACE_ROLES:
        raise Refusal(RefusalKind.NOT_FOUND, "workspace_not_found", headers=NO_STORE)


def _authorize(operation: str, grant: DelegatedGrant) -> None:
    """Refuse the request unless this operation is explicitly open to this credential.

    Raises:
        Refusal: 403 naming which of the three ceilings closed the operation.
    """
    allowance = allowance_for(operation)
    if allowance is None:
        raise Refusal(RefusalKind.FORBIDDEN, "delegated_route_denied", headers=NO_STORE)
    if not allowance.scopes <= grant.scopes:
        raise Refusal(RefusalKind.FORBIDDEN, "delegated_scope_denied", headers=NO_STORE)
    if grant.resource_mode not in allowance.resource_modes:
        raise Refusal(RefusalKind.FORBIDDEN, "delegated_resource_denied", headers=NO_STORE)


def resolve_delegated_request(request: Request) -> Principal:
    """Authenticate and authorize a delegated request, or report that it presents none.

    This runs at the edge, before any body is read, so an unusable credential never
    reaches body decoding and a request the inventory does not open is answered without
    the endpoint seeing an input. A credential presented anywhere the API inventory does
    not classify — a framework documentation route, an unknown path — is not a credential
    at all and shares the same 401 an unknown secret gets.

    While the ``agent_access`` capability is off, every presented secret is refused before
    the credential table is read: a live credential minted earlier must leave no last-use
    mark and take no row lock on a deployment where no scientist has accepted the
    capability, and refusing ahead of the lookup is what guarantees neither happens.

    Authority is resolved on this function's own session, which is closed before it
    returns: the credential row is share-locked only while it is read, so neither the
    lock nor the pool connection outlives the authorization decision.

    Raises:
        HTTPException: 401 on an unusable credential, a conflicting credential pair, an
            unclassified path or a disabled ``agent_access`` capability, 503 when the
            credential row stayed locked past the guard's ceiling.
        Refusal: 403 when the operation, scope set or resource mode does not cover it,
            404 when the granted workspace is no longer live for this bearer.
    """
    from app.core.capabilities import configured_capabilities

    secret = presented_delegated_secret(request.headers)
    if not configured_capabilities()["agent_access"]:
        raise invalid_token_error()
    operation = matched_operation(request.scope)
    if operation not in CLASSIFIED_OPERATIONS:
        raise invalid_token_error()
    authority = SessionLocal()
    try:
        bound_credential_session(authority)
        try:
            grant, user = resolve_delegated_grant(authority, secret)
        except InvalidDelegatedCredential as exc:
            logger.warning("Delegated authentication refused: %s", exc)
            raise invalid_token_error() from None
        except OperationalError as exc:
            logger.warning(
                "Delegated authority timed out on the credential row: %s", type(exc).__name__
            )
            raise authority_busy_error() from None

        principal = _resolve_user_principal(authority, user, busy=authority_busy_error)
        principal.credential_type = "delegated"
        principal.delegated = grant
        principal.credential_expires_at = grant.expires_at
        charge_to_principal(request, principal)
        _authorize(operation, grant)
        _assert_live_workspace(authority, request, principal, grant)
        stale = last_use_due(authority, grant.credential_id)
    finally:
        authority.close()
    if stale:
        record_last_use(engine, grant.credential_id)
    return principal


def enforce_delegated_policy(request: Request) -> Iterator[None]:
    """Admit only the operation the edge authorized, and withhold a stale response.

    ``DelegatedPolicyMiddleware`` authenticates before the body is read and leaves its
    principal on the request; this dependency is the router's own check that the
    operation FastAPI actually matched is the one that was authorized, so a divergence
    between the middleware's route match and the router's cannot open anything. Without
    that principal a presented credential is refused: default deny, not a second lookup.

    The credential is read once more after the endpoint has produced its response and
    before that response is sent. A read that authenticates, parks inside its query while
    the holder revokes, and then completes therefore answers the shared 401 and no body.

    Raises:
        HTTPException: The shared 401 when no edge principal backs the presented
            credential or when that credential stopped being live while the endpoint ran.
        Refusal: 403 when the matched operation is not the authorized one.
    """
    if not selects_delegated_authentication(request.headers):
        yield
        return
    principal = getattr(request.state, "delegated_principal", None)
    if principal is None:
        raise invalid_token_error()
    route = request.scope["route"]
    _authorize(f"{request.method} {route.path_format}", principal.delegated)
    yield
    assert_credential_undisturbed(principal.delegated.credential_id)
