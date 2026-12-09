"""The public profile library: listing its entries, importing one as a proposed profile."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import BodyLimit, no_store_route
from app.api.endpoints.source_file_preview import RULE_REFUSED
from app.api.endpoints.source_profiles import (
    TOO_LARGE_CODE,
    profile_receipt,
    proposal_responses,
    replay_profile_command,
    run_profile_command,
)
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.auth import require_auth
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.commands import require_idempotency_key
from app.core.layout_profile import LAYOUT_PROFILE_INVALID, LayoutRefusal, select_series
from app.core.listing import Offset
from app.core.rate_limit import DATA_LIMIT, QUERY_LIMIT, limiter
from app.db.database import get_db
from app.schemas.auth import Principal
from app.schemas.profile_library import (
    ENTRY_ID_CHARS,
    LIBRARY_PAGE_MAX,
    LibraryImport,
    LibraryPage,
)
from app.schemas.source_files import PREVIEW_BODY_BYTES
from app.schemas.source_profiles import SourceProfileReceiptRead
from app.services import profile_library as library
from app.services import source_profiles as service
from app.services import upload_storage
from app.services.command_receipts import CommandRequest
from app.services.gas_flow_check import GasProblem
from app.services.source_profile_examples import read_example
from app.services.staged_source_files import visible_staged_file

IMPORT_OPERATION = "source_profiles.import_library_entry"

router = APIRouter(
    route_class=no_store_route(
        "invalid_source_profile_request", max_body=BodyLimit(PREVIEW_BODY_BYTES, TOO_LARGE_CODE)
    )
)

_UNRESOLVED = coded_refusal(
    library.RULES_UNRESOLVED,
    rules={
        "type": "array",
        "items": {
            "type": "object",
            "required": ["channel", "field", "value", "reason"],
            "properties": {
                "channel": TEXT,
                "field": {"type": "string", "enum": ["metric", "unit"]},
                "value": TEXT,
                "reason": {
                    "type": "string",
                    "enum": [
                        "unknown",
                        "incompatible",
                        GasProblem.SETPOINT_NEEDS_SETPOINT_METRIC,
                        GasProblem.CHOSEN_UNIT_NOT_MOLAR_FLOW,
                    ],
                },
            },
        },
    },
)
_IMPORT = {
    **proposal_responses(RULE_REFUSED, _UNRESOLVED),
    **refusal_responses(
        404,
        "No such library entry, or no such staged file in the active workspace",
        coded_refusal("not_found"),
    ),
}
EntryId = Annotated[str, Path(min_length=1, max_length=ENTRY_ID_CHARS)]


@router.get(
    "/source-profiles/library",
    response_model=LibraryPage,
    operation_id="list_profile_library",
    responses=validation_responses(coded_refusal("invalid_source_profile_request")),
)
@limiter.limit(DATA_LIMIT)
def list_profile_library(
    request: Request,
    limit: int = Query(LIBRARY_PAGE_MAX, ge=1, le=LIBRARY_PAGE_MAX),
    offset: Offset = 0,
    actor: Principal = Depends(require_auth),
) -> LibraryPage:
    """List the public profile library's entries by id."""
    del actor
    found = library.entries()
    return LibraryPage(
        entries=[entry.summary() for entry in found[offset : offset + limit]],
        total=len(found),
        limit=limit,
        offset=offset,
    )


@router.post(
    "/source-profiles/library/{entry}/import",
    response_model=SourceProfileReceiptRead,
    operation_id="import_profile_library_entry",
    status_code=201,
    responses=_IMPORT,
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def import_profile_library_entry(
    request: Request,
    response: Response,
    entry: EntryId,
    body: LibraryImport,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
    idempotency_key: str = Depends(require_idempotency_key),
) -> SourceProfileReceiptRead:
    """Name a new profile whose first revision proposes a library entry on a staged file.

    The entry's rules resolve to this catalogue's metrics and units, all or none. The
    revision is proposed like any other and takes the same approval.
    """
    found = library.entry(entry)
    name = body.name or found.entry.name
    command = CommandRequest(
        operation=IMPORT_OPERATION,
        idempotency_key=idempotency_key,
        path={"entry": entry},
        body={
            "name": name,
            "source_file_id": str(body.source_file_id),
            "timezone": body.timezone,
            "entry_digest": found.digest(),
            **({} if body.series is None else {"series": body.series.select}),
        },
    )
    outcome = replay_profile_command(db, actor, command)
    if outcome is None:
        layout = found.profile.layout
        if body.series is not None:
            if layout.target != "samples" or not layout.positions("series_key"):
                raise upload_options.coded_refusal(
                    LayoutRefusal(
                        LAYOUT_PROFILE_INVALID,
                        "Only samples entries with a series key select a series",
                        {},
                    )
                )
            layout = select_series(layout, body.series.select)
        rules = library.resolve_rules(db, found)
        example = read_example(
            db,
            visible_staged_file(db, active_workspace(actor).id, body.source_file_id),
            upload_storage.resolve_upload_storage_dir(),
            layout,
            body.timezone,
            rules,
        )
        outcome = run_profile_command(
            request,
            db,
            actor,
            command,
            lambda context: service.create_profile(db, context, name, layout, rules, example),
        )
    return profile_receipt(
        response, outcome, location=lambda created: f"/api/source-profiles/{created}"
    )
