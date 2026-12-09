"""Session-only management of delegated credentials; the secret is shown exactly once."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.command_routes import no_store_route, run_scoped_command
from app.core.authorization import (
    active_workspace,
    require_workspace_admin,
    require_workspace_scientist,
    require_workspace_viewer,
)
from app.core.capabilities import require_capability_enabled
from app.core.commands import (
    apply_receipt_headers,
    require_idempotency_key,
)
from app.core.rate_limit import AUTH_LIMIT, DATA_LIMIT, limiter
from app.db.database import get_db
from app.kernel.wire import NO_STORE
from app.models.domain import CredentialRevocationReason, DelegatedCredential
from app.schemas.auth import Principal
from app.schemas.capabilities import SwitchableCapability
from app.schemas.delegated_credentials import (
    DelegatedCredentialCreate,
    DelegatedCredentialCreated,
    DelegatedCredentialList,
    DelegatedCredentialSummary,
)
from app.services.command_receipts import (
    CommandContext,
    CommandRequest,
    CommandResult,
    command_budget,
)
from app.services.delegated_credentials import (
    create_credential,
    list_credentials,
    revoke_credential,
    summarize,
)

router = APIRouter(route_class=no_store_route("invalid_credential_request"))

HUMAN_SESSION_REQUIRED_DETAIL = {"code": "human_session_required"}
MINTING_ROLE = "scientist"
HOLDER_ROLE = "viewer"
ADMIN_ROLE = "admin"
REVOKE_OPERATION = "delegated_credential.revoke"
ADMIN_REVOKE_OPERATION = "delegated_credential.admin_revoke"


def _human_agent_access(actor: Principal) -> Principal:
    if actor.principal_type != "user" or actor.credential_type != "session":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=HUMAN_SESSION_REQUIRED_DETAIL,
        )
    require_capability_enabled("agent_access")
    return actor


def require_minting_access(actor: Principal = Depends(require_workspace_scientist)) -> Principal:
    """Admit a signed-in scientist or admin to minting while ``agent_access`` is on.

    A credential borrows its holder's live membership, so minting one is delegating
    authority rather than reading it: a viewer or technician cannot, and neither can a
    principal that presented no session at all — a service key, another delegated
    credential, or the development persona ``AUTH_MODE=disabled`` resolves.
    Authorization runs before the capability, as it does for the artifact command routes.

    Raises:
        HTTPException: 403 ``human_session_required`` when the caller is not a human
            session, 404 ``capability_unavailable`` while the capability is disabled.
    """
    return _human_agent_access(actor)


def require_holder_access(actor: Principal = Depends(require_workspace_viewer)) -> Principal:
    """Admit any signed-in member to their own credentials while ``agent_access`` is on.

    Listing and revoking only expose or remove the caller's own delegation, so a holder
    demoted below scientist can still find and end a credential that keeps working at its
    clamped ceiling.

    Raises:
        HTTPException: 403 ``human_session_required`` when the caller is not a human
            session, 404 ``capability_unavailable`` while the capability is disabled.
    """
    return _human_agent_access(actor)


@router.get(
    "/api-tokens",
    response_model=DelegatedCredentialList,
    operation_id="list_api_tokens",
    dependencies=[Depends(require_holder_access)],
)
@limiter.limit(DATA_LIMIT)
def get_api_tokens(
    request: Request,
    response: Response,
    actor: Principal = Depends(require_holder_access),
    db: Session = Depends(get_db),
) -> DelegatedCredentialList:
    """List the caller's own credentials in the active workspace, with no secret material."""
    response.headers.update(NO_STORE)
    return DelegatedCredentialList(
        credentials=list_credentials(db, user_id=actor.id, workspace_id=active_workspace(actor).id)
    )


@router.post(
    "/api-tokens",
    response_model=DelegatedCredentialCreated,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_api_token",
    dependencies=[Depends(require_minting_access)],
)
@limiter.limit(AUTH_LIMIT)
def post_api_token(
    request: Request,
    response: Response,
    body: DelegatedCredentialCreate,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_minting_access),
    db: Session = Depends(get_db),
) -> DelegatedCredentialCreated:
    """Mint one credential and return its secret once; a replay returns metadata only."""
    minted: dict[str, str] = {}

    def handler(context: CommandContext) -> CommandResult:
        credential, secret = create_credential(
            db,
            actor=actor,
            audit=context.audit,
            workspace_id=context.workspace_id,
            request=body,
        )
        minted["secret"] = secret
        return CommandResult(
            status_code=201,
            result_kind="delegated_credential",
            result_id=credential.id,
            record_revision=None,
            context_revision=None,
        )

    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="delegated_credential.create",
            idempotency_key=key,
            path={},
            body=body.model_dump(mode="json"),
        ),
        handler=handler,
        check_visibility=lambda: None,
        minimum_role=MINTING_ROLE,
        capability="agent_access",
    )

    credential = db.get_one(DelegatedCredential, outcome.receipt.result_id)
    apply_receipt_headers(
        response,
        outcome.receipt,
        replayed=outcome.replayed,
        location=f"/api/api-tokens/{credential.id}",
    )
    return DelegatedCredentialCreated(
        credential=summarize(db, credential),
        secret=None if outcome.replayed else minted["secret"],
        secret_available=not outcome.replayed,
    )


def _revoke(
    request: Request,
    response: Response,
    db: Session,
    actor: Principal,
    token_id: UUID,
    *,
    operation: str,
    minimum_role: str,
    capability: SwitchableCapability | None,
    holder_id: UUID | None,
    reason: CredentialRevocationReason,
) -> DelegatedCredentialSummary:
    revoked: dict[str, DelegatedCredentialSummary] = {}

    def handler(context: CommandContext) -> CommandResult:
        credential = revoke_credential(
            db,
            audit=context.audit,
            credential_id=token_id,
            reason=reason,
            workspace_id=context.workspace_id,
            holder_id=holder_id,
        )
        revoked["summary"] = summarize(db, credential)
        return CommandResult(
            status_code=200,
            result_kind="delegated_credential",
            result_id=credential.id,
            record_revision=None,
            context_revision=None,
        )

    outcome = run_scoped_command(
        request,
        db,
        actor,
        CommandRequest(
            operation=operation,
            idempotency_key=str(token_id),
            path={"token_id": str(token_id)},
            body={},
        ),
        handler=handler,
        check_visibility=lambda: None,
        minimum_role=minimum_role,
        capability=capability,
    )
    apply_receipt_headers(response, outcome.receipt, replayed=outcome.replayed)
    if not outcome.replayed:
        return revoked["summary"]
    with command_budget(db, operation):
        return summarize(db, db.get_one(DelegatedCredential, outcome.receipt.result_id))


@router.post(
    "/api-tokens/{token_id}/revoke",
    response_model=DelegatedCredentialSummary,
    operation_id="revoke_api_token",
    dependencies=[Depends(require_holder_access)],
)
@limiter.limit(AUTH_LIMIT)
def post_api_token_revocation(
    request: Request,
    response: Response,
    token_id: UUID,
    actor: Principal = Depends(require_holder_access),
    db: Session = Depends(get_db),
) -> DelegatedCredentialSummary:
    """Revoke one of the caller's credentials; a repeat replays the first revocation."""
    return _revoke(
        request,
        response,
        db,
        actor,
        token_id,
        operation=REVOKE_OPERATION,
        minimum_role=HOLDER_ROLE,
        capability="agent_access",
        holder_id=actor.id,
        reason=CredentialRevocationReason.REVOKED_BY_HOLDER,
    )


@router.post(
    "/workspace-api-tokens/{token_id}/revoke",
    response_model=DelegatedCredentialSummary,
    operation_id="revoke_workspace_api_token",
    dependencies=[Depends(require_workspace_admin)],
    responses={404: {"description": "No credential in the active workspace has this id"}},
)
@limiter.limit(AUTH_LIMIT)
def post_workspace_api_token_revocation(
    request: Request,
    response: Response,
    token_id: UUID,
    actor: Principal = Depends(require_workspace_admin),
    db: Session = Depends(get_db),
) -> DelegatedCredentialSummary:
    """Revoke any member's credential in the active workspace; a repeat replays it.

    Not gated on ``agent_access``: a credential an admin could not revoke while the
    capability is off would authenticate again once it is on.
    """
    return _revoke(
        request,
        response,
        db,
        actor,
        token_id,
        operation=ADMIN_REVOKE_OPERATION,
        minimum_role=ADMIN_ROLE,
        capability=None,
        holder_id=None,
        reason=CredentialRevocationReason.REVOKED_BY_WORKSPACE_ADMIN,
    )
