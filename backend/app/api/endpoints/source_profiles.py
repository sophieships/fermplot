"""Source profiles: naming one, proposing, approving and rejecting revisions, retiring, reading."""

from collections.abc import Callable
from functools import partial
from typing import Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.admission import get_scientific_db
from app.api.command_routes import BodyLimit, command_receipt, no_store_route, run_scoped_command
from app.api.endpoints.source_file_preview import PAST_BOUND, RULE_REFUSED
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.auth import (
    active_workspace,
    apply_receipt_headers,
    optional_idempotency_key,
    require_idempotency_key,
    require_workspace_technician,
    require_workspace_viewer,
)
from app.core.layout_profile import LayoutProfile, profile_digest
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, QUERY_LIMIT, limiter
from app.db.database import get_db
from app.kernel.wire import versioned_etag
from app.schemas.auth import Principal
from app.schemas.source_files import PREVIEW_BODY_BYTES
from app.schemas.source_profiles import (
    SOURCE_PROFILE_PAGE_MAX,
    SourceProfileApproval,
    SourceProfileCreate,
    SourceProfilePage,
    SourceProfilePinnedSourcePage,
    SourceProfileProposal,
    SourceProfileRead,
    SourceProfileReceiptRead,
    SourceProfileResultRead,
    SourceProfileRevisionRead,
)
from app.services import source_profile_reads, upload_storage
from app.services import source_profiles as service
from app.services.channel_rules import Rules, pin_rules, rules_digest
from app.services.command_receipts import (
    CommandContext,
    CommandOutcome,
    CommandRequest,
    CommandResult,
    replay_command,
)
from app.services.gas_flow_check import GasProblem
from app.services.source_profile_examples import Example, read_example
from app.services.staged_source_files import visible_staged_file

TOO_LARGE_CODE = "source_profile_request_too_large"

router = APIRouter(
    route_class=no_store_route(
        "invalid_source_profile_request", max_body=BodyLimit(PREVIEW_BODY_BYTES, TOO_LARGE_CODE)
    )
)

_CODED: dict[str, object] = {"type": "object", "required": ["code"], "properties": {"code": TEXT}}
_INVALID = coded_refusal("invalid_source_profile_request")
_NOT_FOUND = refusal_responses(
    404,
    "No such profile, revision or staged file in the active workspace",
    coded_refusal("not_found"),
)
_CONFLICT = refusal_responses(
    409, "The profile, revision or example refuses the command, or the key was reused", _CODED
)
_WRITE = {**_NOT_FOUND, **_CONFLICT, **validation_responses(_INVALID)}
_PROPOSAL_RULE_REFUSED = {
    **RULE_REFUSED,
    "properties": {
        **cast(dict[str, object], RULE_REFUSED["properties"]),
        "reason": {
            "type": "string",
            "enum": [
                GasProblem.SETPOINT_NEEDS_SETPOINT_METRIC,
                GasProblem.CHOSEN_UNIT_NOT_MOLAR_FLOW,
            ],
        },
    },
}


def proposal_responses(*details: dict[str, object]) -> dict[int | str, dict[str, Any]]:
    """Declare a proposal's refusals and its route-specific 422 details."""
    return {
        **_NOT_FOUND,
        **_CONFLICT,
        **refusal_responses(
            413,
            "The request body, or the example file, is over a preview bound",
            coded_refusal(TOO_LARGE_CODE),
            PAST_BOUND,
        ),
        **validation_responses(
            _INVALID,
            *upload_options.LAYOUT_DOCUMENT_REFUSALS,
            *details,
        ),
    }


_PROPOSAL = proposal_responses(_PROPOSAL_RULE_REFUSED)


def profile_receipt(
    response: Response,
    outcome: CommandOutcome,
    profile_id: UUID | None = None,
    *,
    location: Callable[[UUID], str] | None = None,
) -> SourceProfileReceiptRead:
    """Answer a profile command with its receipt, the profile's ETag and any ``Location``."""
    receipt = outcome.receipt
    result = SourceProfileResultRead.model_validate(
        {
            "kind": receipt.result_kind,
            "id": receipt.result_id,
            "record_revision": str(receipt.result_record_revision),
        }
    )
    apply_receipt_headers(
        response,
        receipt,
        replayed=outcome.replayed,
        etag=versioned_etag(
            service.PROFILE_KIND, profile_id or result.id, int(result.record_revision)
        ),
        location=None if location is None else location(result.id),
    )
    return command_receipt(receipt, SourceProfileReceiptRead, result=result)


def _visible(
    db: Session, workspace_id: UUID, profile_id: UUID, revision_id: UUID | None = None
) -> None:
    if revision_id is None:
        service.visible_profile(db, workspace_id, profile_id)
    else:
        service.visible_revision(db, workspace_id, profile_id, revision_id)


def replay_profile_command(
    db: Session,
    actor: Principal,
    command: CommandRequest,
    check_visibility: Callable[[], None] = lambda: None,
) -> CommandOutcome | None:
    """Return the outcome a reused key already committed, before any preview is read.

    A hidden target is the generic 404 before the receipt is looked up, as on the runner.
    """
    return replay_command(
        db,
        actor=actor,
        minimum_role="technician",
        capability=None,
        request=command,
        check_visibility=check_visibility,
    )


def run_profile_command(
    request: Request,
    db: Session,
    actor: Principal,
    command: CommandRequest,
    handler: Callable[[CommandContext], CommandResult],
    check_visibility: Callable[[], None] = lambda: None,
) -> CommandOutcome:
    """Run a profile command for a workspace technician on the scoped command runner."""
    return run_scoped_command(
        request,
        db,
        actor,
        command,
        handler=handler,
        check_visibility=check_visibility,
        minimum_role="technician",
        capability=None,
    )


def _proposed(body: SourceProfileProposal, layout: LayoutProfile) -> dict[str, str | None]:
    return {
        "source_file_id": str(body.source_file_id),
        "timezone": body.timezone,
        "layout_digest": profile_digest(layout),
        "rules_digest": rules_digest(body.channels),
        **({"sample_order": body.sample_order.value} if body.sample_order is not None else {}),
    }


def _example(
    db: Session,
    workspace_id: UUID,
    body: SourceProfileProposal,
    layout: LayoutProfile,
    rules: Rules,
) -> Example:
    return read_example(
        db,
        visible_staged_file(db, workspace_id, body.source_file_id),
        upload_storage.resolve_upload_storage_dir(),
        layout,
        body.timezone,
        rules,
    )


@router.post(
    "/source-profiles",
    response_model=SourceProfileReceiptRead,
    operation_id="create_source_profile",
    status_code=201,
    responses=_PROPOSAL,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def create_source_profile(
    request: Request,
    response: Response,
    body: SourceProfileCreate,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
) -> SourceProfileReceiptRead:
    """Name a new profile and propose its first revision, previewed on a staged example file.

    A layout the preview refuses is still proposed; its revision cannot be approved. A
    metric rule sent without its fingerprints is pinned to the catalogue as it stands.
    """
    layout = upload_options.parse_layout_document(body.layout)
    workspace_id = active_workspace(actor).id
    command = CommandRequest(
        operation="source_profiles.create",
        idempotency_key=idempotency_key,
        path={},
        body={"name": body.name, **_proposed(body, layout)},
    )
    outcome = replay_profile_command(db, actor, command)
    if outcome is None:
        rules = pin_rules(db, body.channels, for_proposal=True)
        example = _example(db, workspace_id, body, layout, rules)
        outcome = run_profile_command(
            request,
            db,
            actor,
            command,
            lambda context: service.create_profile(
                db, context, body.name, layout, rules, example, sample_order=body.sample_order
            ),
        )
    return profile_receipt(
        response, outcome, location=lambda created: f"/api/source-profiles/{created}"
    )


@router.get(
    "/source-profiles",
    response_model=SourceProfilePage,
    operation_id="list_source_profiles",
    responses=validation_responses(_INVALID, coded_refusal("invalid_cursor")),
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_source_profiles(
    request: Request,
    limit: int = Query(25, ge=1, le=SOURCE_PROFILE_PAGE_MAX),
    cursor: str | None = Query(None, max_length=512),
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> SourceProfilePage:
    """List this workspace's source profiles newest first, retired ones included."""
    return source_profile_reads.read_profiles(
        db, active_workspace(actor).id, limit=limit, cursor=cursor
    )


@router.get(
    "/source-profiles/{profile_id}",
    response_model=SourceProfileRead,
    operation_id="get_source_profile",
    responses={**_NOT_FOUND, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_source_profile(
    request: Request,
    response: Response,
    profile_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_scientific_db, scope="function"),
) -> SourceProfileRead:
    """Read one profile with every revision and its latest approved revision."""
    profile = source_profile_reads.read_profile(db, active_workspace(actor).id, profile_id)
    response.headers["ETag"] = versioned_etag(
        service.PROFILE_KIND, profile.id, profile.record_revision
    )
    return profile


@router.post(
    "/source-profiles/{profile_id}/revisions",
    response_model=SourceProfileReceiptRead,
    operation_id="propose_source_profile_revision",
    status_code=201,
    responses={
        **_PROPOSAL,
        **refusal_responses(412, "If-Match names a stale record revision", _CODED),
        **refusal_responses(428, "If-Match is required", _CODED),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def propose_source_profile_revision(
    request: Request,
    response: Response,
    profile_id: UUID,
    body: SourceProfileProposal,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
    if_match: str | None = Header(None, alias="If-Match"),
) -> SourceProfileReceiptRead:
    """Propose the profile's next revision, previewed on a staged example file.

    ``If-Match`` names the profile's current record revision. A layout the preview refuses
    is still proposed; its revision cannot be approved. A metric rule sent without its
    fingerprints is pinned to the catalogue as it stands.
    """
    layout = upload_options.parse_layout_document(body.layout)
    workspace_id = active_workspace(actor).id
    command = CommandRequest(
        operation="source_profiles.propose_revision",
        idempotency_key=idempotency_key,
        path={"profile_id": str(profile_id)},
        body=_proposed(body, layout),
        precondition=if_match,
    )
    visible = partial(_visible, db, workspace_id, profile_id)
    outcome = replay_profile_command(db, actor, command, visible)
    if outcome is None:
        service.check_proposal(db, workspace_id, profile_id, if_match)
        rules = pin_rules(db, body.channels, for_proposal=True)
        example = _example(db, workspace_id, body, layout, rules)
        outcome = run_profile_command(
            request,
            db,
            actor,
            command,
            lambda context: service.propose_revision(
                db, context, profile_id, layout, rules, example, sample_order=body.sample_order
            ),
            visible,
        )
    return profile_receipt(
        response,
        outcome,
        profile_id,
        location=lambda revision: f"/api/source-profiles/{profile_id}/revisions/{revision}",
    )


@router.get(
    "/source-profiles/{profile_id}/revisions/{revision_id}",
    response_model=SourceProfileRevisionRead,
    operation_id="get_source_profile_revision",
    responses={**_NOT_FOUND, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def get_source_profile_revision(
    request: Request,
    profile_id: UUID,
    revision_id: UUID,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> SourceProfileRevisionRead:
    """Read one revision with the layout and pinned channel rules its body holds."""
    return source_profile_reads.read_revision(
        db, active_workspace(actor).id, profile_id, revision_id
    )


@router.get(
    "/source-profiles/{profile_id}/revisions/{revision_id}/sources",
    response_model=SourceProfilePinnedSourcePage,
    operation_id="list_source_profile_revision_sources",
    responses={**_NOT_FOUND, **validation_responses(_INVALID)},
    dependencies=[Depends(require_workspace_viewer)],
)
@limiter.limit(DATA_LIMIT)
def list_source_profile_revision_sources(
    request: Request,
    profile_id: UUID,
    revision_id: UUID,
    limit: int = Query(100, ge=1, le=200),
    offset: Offset = 0,
    actor: Principal = Depends(require_workspace_viewer),
    db: Session = Depends(get_db),
) -> SourceProfilePinnedSourcePage:
    """List sources whose current rules pin names the revision, oldest first."""
    return source_profile_reads.read_pinned_sources(
        db, active_workspace(actor).id, profile_id, revision_id, limit=limit, offset=offset
    )


@router.post(
    "/source-profiles/{profile_id}/revisions/{revision_id}/approve",
    response_model=SourceProfileReceiptRead,
    operation_id="approve_source_profile_revision",
    responses={
        **_WRITE,
        **refusal_responses(403, "Only a person on their own session approves", _CODED),
        **refusal_responses(413, "The example file exceeds a preview bound", PAST_BOUND),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def approve_source_profile_revision(
    request: Request,
    response: Response,
    profile_id: UUID,
    revision_id: UUID,
    body: SourceProfileApproval,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Depends(optional_idempotency_key),
) -> SourceProfileReceiptRead:
    """Approve a proposed revision, bound to the digest of the preview the approver saw.

    ``source_file_id`` is a staged file holding the example's bytes, which may be staged
    again once the first copy expires. The server previews it again under the revision
    and refuses an approval whose digest differs or whose preview carries a refusal, and
    one whose channel rules pin a metric row or unit tree the catalogue no longer holds.
    Approval queues a job to record exact table matches in unexpired staged files.
    """
    workspace_id = active_workspace(actor).id
    command = CommandRequest(
        operation="source_profiles.approve_revision",
        idempotency_key=idempotency_key,
        path={"profile_id": str(profile_id), "revision_id": str(revision_id)},
        body=body.model_dump(mode="json"),
    )
    visible = partial(_visible, db, workspace_id, profile_id, revision_id)
    outcome = replay_profile_command(db, actor, command, visible)
    if outcome is None:
        preview_epoch = service.check_approval(
            db,
            actor,
            workspace_id,
            profile_id,
            revision_id,
            body,
            upload_storage.resolve_upload_storage_dir(),
        )
        db.rollback()
        outcome = run_profile_command(
            request,
            db,
            actor,
            command,
            lambda context: service.decide_revision(
                db,
                context,
                profile_id,
                revision_id,
                body,
                upload_storage.resolve_upload_storage_dir(),
                preview_epoch=preview_epoch,
            ),
            visible,
        )
    return profile_receipt(response, outcome, profile_id)


@router.post(
    "/source-profiles/{profile_id}/revisions/{revision_id}/reject",
    response_model=SourceProfileReceiptRead,
    operation_id="reject_source_profile_revision",
    responses=_WRITE,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def reject_source_profile_revision(
    request: Request,
    response: Response,
    profile_id: UUID,
    revision_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Depends(optional_idempotency_key),
) -> SourceProfileReceiptRead:
    """Reject a proposed revision; it stays in the profile's history and is never approved."""
    workspace_id = active_workspace(actor).id
    outcome = run_profile_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="source_profiles.reject_revision",
            idempotency_key=idempotency_key,
            path={"profile_id": str(profile_id), "revision_id": str(revision_id)},
            body={},
        ),
        lambda context: service.decide_revision(
            db, context, profile_id, revision_id, None, upload_storage.resolve_upload_storage_dir()
        ),
        lambda: _visible(db, workspace_id, profile_id, revision_id),
    )
    return profile_receipt(response, outcome, profile_id)


@router.post(
    "/source-profiles/{profile_id}/retire",
    response_model=SourceProfileReceiptRead,
    operation_id="retire_source_profile",
    responses=_WRITE,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(DATA_LIMIT)
def retire_source_profile(
    request: Request,
    response: Response,
    profile_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Depends(optional_idempotency_key),
) -> SourceProfileReceiptRead:
    """Retire a profile for good: it takes no new revision, decision or upload after it."""
    workspace_id = active_workspace(actor).id
    outcome = run_profile_command(
        request,
        db,
        actor,
        CommandRequest(
            operation="source_profiles.retire",
            idempotency_key=idempotency_key,
            path={"profile_id": str(profile_id)},
            body={},
        ),
        lambda context: service.retire_profile(db, context, profile_id),
        lambda: _visible(db, workspace_id, profile_id),
    )
    return profile_receipt(response, outcome, profile_id)
