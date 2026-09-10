"""Session-only management of delegated credentials; the secret is shown exactly once."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.api.command_routes import no_store_route
from app.core.auth import workspace_enforcement_enabled
from app.core.authorization import active_workspace, require_workspace_scientist
from app.core.capabilities import require_capability_enabled
from app.core.commands import (
    COMMAND_CACHE_CONTROL,
    RECEIPT_ID_HEADER,
    REPLAYED_HEADER,
    require_idempotency_key,
)
from app.core.delegated_credentials import NO_STORE
from app.core.delegated_policy import DELEGATED_UNAVAILABLE_DETAIL
from app.core.rate_limit import AUTH_LIMIT, DATA_LIMIT, limiter
from app.db.database import get_db
from app.models.domain import DelegatedCredential
from app.schemas.auth import Principal
from app.schemas.delegated_credentials import (
    DelegatedCredentialCreate,
    DelegatedCredentialCreated,
    DelegatedCredentialList,
    DelegatedCredentialSummary,
)
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandRequest, CommandResult, execute_command
from app.services.delegated_credentials import (
    DelegatedCredentialLimitReached,
    create_credential,
    list_credentials,
    revoke_credential,
    summarize,
)
from app.api.endpoints.experiments import command_http_errors

router = APIRouter(route_class=no_store_route("invalid_credential_request"))

HUMAN_SESSION_REQUIRED_DETAIL = {"code": "human_session_required"}
CREDENTIAL_LIMIT_DETAIL = {"code": "delegated_credential_limit_reached"}
MANAGEMENT_ROLE = "scientist"


def require_human_session(
    actor: Principal = Depends(require_workspace_scientist),
) -> Principal:
    """Admit only a signed-in scientist or admin to the credential surface.

    A credential borrows its holder's live membership, so minting one is delegating
    authority rather than reading it: a viewer or technician cannot, and neither can a
    principal that presented no session at all — a service key, another delegated
    credential, or the development persona ``AUTH_MODE=disabled`` resolves.

    Raises:
        HTTPException: 503 ``delegated_access_unavailable`` when the workspace boundary
            that would govern the credential is inactive, 403 ``human_session_required``
            when the caller is not a human session.
    """
    if not workspace_enforcement_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=DELEGATED_UNAVAILABLE_DETAIL,
            headers=NO_STORE,
        )
    if actor.principal_type != "user" or actor.credential_type != "session":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=HUMAN_SESSION_REQUIRED_DETAIL,
        )
    return actor


def require_agent_access(actor: Principal = Depends(require_human_session)) -> Principal:
    """Open the credential surface only while the ``agent_access`` capability is on.

    Authorization runs first, as it does for the artifact command routes, so a caller
    who could never manage credentials is told so before the capability is consulted;
    listing is gated with minting and revocation because a deployment that has not
    accepted agent access holds nothing a scientist may act on.

    Raises:
        HTTPException: 404 ``capability_unavailable`` while the capability is disabled.
    """
    require_capability_enabled("agent_access")
    return actor


@router.get(
    "/api-tokens",
    response_model=DelegatedCredentialList,
    operation_id="list_api_tokens",
    dependencies=[Depends(require_agent_access)],
)
@limiter.limit(DATA_LIMIT)
def get_api_tokens(
    request: Request,
    response: Response,
    actor: Principal = Depends(require_agent_access),
    db: Session = Depends(get_db),
) -> DelegatedCredentialList:
    """List the caller's own credentials in the active workspace, with no secret material."""
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    return DelegatedCredentialList(
        credentials=list_credentials(
            db, user_id=actor.id, workspace_id=active_workspace(actor).id
        )
    )


@router.post(
    "/api-tokens",
    response_model=DelegatedCredentialCreated,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_api_token",
    dependencies=[Depends(require_agent_access)],
)
@limiter.limit(AUTH_LIMIT)
def post_api_token(
    request: Request,
    response: Response,
    body: DelegatedCredentialCreate,
    key: str = Depends(require_idempotency_key),
    actor: Principal = Depends(require_agent_access),
    db: Session = Depends(get_db),
) -> DelegatedCredentialCreated:
    """Mint one credential and return its secret once; a replay returns metadata only."""
    minted: dict[str, str] = {}

    def handler(context) -> CommandResult:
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

    try:
        with command_http_errors():
            outcome = execute_command(
                db,
                actor=actor,
                audit=AuditContext.from_request(request, actor),
                minimum_role=MANAGEMENT_ROLE,
                capability="agent_access",
                request=CommandRequest(
                    operation="delegated_credential.create",
                    idempotency_key=key,
                    path={},
                    body=body.model_dump(mode="json"),
                ),
                handler=handler,
                check_visibility=lambda: None,
            )
    except DelegatedCredentialLimitReached as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=CREDENTIAL_LIMIT_DETAIL
        ) from exc

    credential = db.get(DelegatedCredential, outcome.receipt.result_id)
    response.status_code = outcome.receipt.status_code
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    response.headers[RECEIPT_ID_HEADER] = str(outcome.receipt.id)
    response.headers["Location"] = f"/api/api-tokens/{credential.id}"
    if outcome.replayed:
        response.headers[REPLAYED_HEADER] = "true"
    return DelegatedCredentialCreated(
        credential=summarize(db, credential),
        secret=None if outcome.replayed else minted["secret"],
        secret_available=not outcome.replayed,
    )


@router.post(
    "/api-tokens/{token_id}/revoke",
    response_model=DelegatedCredentialSummary,
    operation_id="revoke_api_token",
    dependencies=[Depends(require_agent_access)],
)
@limiter.limit(AUTH_LIMIT)
def post_api_token_revocation(
    request: Request,
    response: Response,
    token_id: UUID,
    actor: Principal = Depends(require_agent_access),
    db: Session = Depends(get_db),
) -> DelegatedCredentialSummary:
    """Revoke one of the caller's credentials; repeating the call changes nothing."""
    credential = revoke_credential(
        db,
        actor=actor,
        audit=AuditContext.from_request(request, actor),
        workspace_id=active_workspace(actor).id,
        credential_id=token_id,
    )
    summary = summarize(db, credential)
    db.commit()
    response.headers["Cache-Control"] = COMMAND_CACHE_CONTROL
    return summary
