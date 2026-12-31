"""Route-aware delegated policy: the dispatch guard over the delegated route inventory."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping

from fastapi import Request
from fastapi.routing import iter_route_contexts
from limits import parse
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.routing import Match
from starlette.types import Scope

from app.auth.authentication import (
    _parse_workspace_id,
    _resolve_user_principal,
    charge_to_principal,
)
from app.auth.delegated_credentials import (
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
from app.core.delegated_inventory import CLASSIFIED_OPERATIONS, allowance_for
from app.core.rate_limit import STAGE_LIMIT, limiter
from app.db.database import SessionLocal, engine
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.roles import WORKSPACE_ROLES, role_at_least
from app.kernel.wire import NO_STORE, WORKSPACE_ID_HEADER
from app.models.domain import DelegatedScope, Role, Workspace, WorkspaceMembership
from app.schemas.auth import DelegatedGrant, Principal

logger = logging.getLogger(__name__)


def _credential_candidates(headers: Mapping[str, str]) -> list[str]:
    authorization = headers.get("Authorization")
    bearer = (
        authorization[7:]
        if authorization is not None and authorization.startswith("Bearer ")
        else None
    )
    api_key = headers.get("X-API-Key")
    return [value for value in (bearer, api_key) if value is not None]


def selects_delegated_authentication(headers: Mapping[str, str]) -> bool:
    """Report whether either credential header presents a delegated secret."""
    return any(looks_delegated(value) for value in _credential_candidates(headers))


def presented_delegated_secret(headers: Mapping[str, str]) -> str:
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
    """Return the first full match's operation, checking the selected route if available."""
    selected = scope.get("route")
    for route in iter_route_contexts(scope["app"].routes):
        match, _ = route.matches(scope)
        if match is Match.FULL:
            if selected is not None and selected is not route.original_route:
                return None
            path = route.path_format or route.path
            return f"{scope['method']} {path}" if path is not None else None
    return None


def _active_workspace_role(db: Session, *, user_id: object, workspace_id: object) -> str | None:
    return (
        db.query(Role.name)
        .join(WorkspaceMembership, WorkspaceMembership.role_id == Role.id)
        .join(Workspace, Workspace.id == WorkspaceMembership.workspace_id)
        .filter(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user_id,
            WorkspaceMembership.is_active.is_(True),
            Workspace.status == "active",
        )
        .scalar()
    )


def _assert_export_admin_still_live(principal: Principal, grant: DelegatedGrant) -> None:
    authority = SessionLocal()
    try:
        bound_credential_session(authority)
        role = _active_workspace_role(
            authority, user_id=principal.id, workspace_id=grant.workspace_id
        )
    finally:
        authority.close()
    if role not in WORKSPACE_ROLES:
        raise Refusal(RefusalKind.NOT_FOUND, "workspace_not_found", headers=NO_STORE)
    if not role_at_least(role, "admin"):
        raise Refusal(RefusalKind.FORBIDDEN, "workspace_permission_denied", headers=NO_STORE)


def _assert_live_workspace(
    db: Session,
    request: Request,
    principal: Principal,
    grant: DelegatedGrant,
    operation: str | None,
) -> None:
    """Refuse a request the credential's workspace grant no longer supports.

    Every allowed operation runs this, including the global metric catalogue, which
    reads no workspace of its own and would otherwise never test the grant. Admin-minted
    ``export:read`` operations also verify the holder still retains a live ``admin``
    membership so demoting an admin closes export access immediately while keeping
    the effective role clamped to ``role_ceiling``.

    Raises:
        Refusal: 404 ``workspace_not_found`` when the request selects another
            workspace, when the bearer's membership of the granted one is gone or
            inactive, when that workspace is not active, or when the live role is not
            one the ceiling can be compared against; 403 ``workspace_permission_denied``
            when an ``export:read`` operation is called after the holder lost ``admin``.
    """
    selected = _parse_workspace_id(request.headers.get(WORKSPACE_ID_HEADER))
    if selected is not None and selected != grant.workspace_id:
        raise Refusal(RefusalKind.NOT_FOUND, "workspace_not_found", headers=NO_STORE)
    role = _active_workspace_role(db, user_id=principal.id, workspace_id=grant.workspace_id)
    if role not in WORKSPACE_ROLES:
        raise Refusal(RefusalKind.NOT_FOUND, "workspace_not_found", headers=NO_STORE)
    allowance = allowance_for(operation) if operation is not None else None
    if (
        allowance is not None
        and DelegatedScope.EXPORT_READ.value in allowance.scopes
        and not role_at_least(role, "admin")
    ):
        raise Refusal(RefusalKind.FORBIDDEN, "workspace_permission_denied", headers=NO_STORE)


def _authorize(operation: str | None, grant: DelegatedGrant) -> None:
    """Refuse the request unless this operation is explicitly open to this credential.

    Raises:
        Refusal: 403 naming which of the three ceilings closed the operation.
    """
    allowance = allowance_for(operation) if operation is not None else None
    if allowance is None:
        raise Refusal(RefusalKind.FORBIDDEN, "delegated_route_denied", headers=NO_STORE)
    if not allowance.accepts(grant.scopes):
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
    from app.auth.capabilities import configured_capabilities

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
        if DelegatedScope.FILES_STAGE.value in grant.scopes:
            # Charge denied routes and malformed bodies before the durable use record.
            identity = f"folder:{grant.credential_id}"
            if limiter.enabled and not limiter.limiter.hit(parse(STAGE_LIMIT), identity):
                raise Refusal(RefusalKind.RATE_LIMITED, "folder_rate_limited", headers=NO_STORE)
            request.state.budget_identity = identity
            request.state.folder_audit = (principal, grant, operation)
        else:
            charge_to_principal(request, principal)
        _authorize(operation, grant)
        _assert_live_workspace(authority, request, principal, grant, operation)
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
    operation = matched_operation(request.scope) if "route" in request.scope else None
    _authorize(operation, principal.delegated)
    allowance = allowance_for(operation) if operation is not None else None
    yield
    try:
        assert_credential_undisturbed(principal.delegated.credential_id)
        if allowance is not None and DelegatedScope.EXPORT_READ.value in allowance.scopes:
            _assert_export_admin_still_live(principal, principal.delegated)
    except BaseException:
        for prepared_path in getattr(request.state, "prepared_bundle_paths", ()):
            prepared_path.unlink(missing_ok=True)
        raise
