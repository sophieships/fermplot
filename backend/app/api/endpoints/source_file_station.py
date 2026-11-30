"""Reading a staged ambr250 station ZIP's channels before an upload names them, with no write."""

from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api import upload_options
from app.api.command_routes import no_store_route
from app.api.endpoints import upload as upload_endpoint
from app.api.refusals import TEXT, coded_refusal, refusal_responses, validation_responses
from app.core.ambr.catalog import ChannelDefinition
from app.core.ambr.options import StationChannel, station_channels
from app.core.ambr.package import StationPackage
from app.core.ambr.refusal import AmbrRefusal
from app.core.authorization import active_workspace, require_workspace_technician
from app.core.rate_limit import QUERY_LIMIT, limiter
from app.db.database import get_db
from app.kernel.refusals import NotVisible
from app.schemas.auth import Principal
from app.schemas.source_file_station import StationChannelRead, StationChannelsRead
from app.services.staged_source_files import visible_staged_file

router = APIRouter(route_class=no_store_route("invalid_source_file_request"))


def _channel_read(channel: StationChannel) -> StationChannelRead:
    definition = channel.definition or ChannelDefinition(channel.key, None, None, None, None, None)
    return StationChannelRead(
        variable_key=channel.key,
        name=definition.name,
        units=definition.units,
        role=definition.role,
        mode=definition.mode,
        datatype=definition.datatype,
        code=channel.code,
        default=channel.default,
    )


@router.get(
    "/source-files/{source_file_id}/ambr-channels",
    response_model=StationChannelsRead,
    operation_id="list_source_file_ambr_channels",
    responses={
        **refusal_responses(
            404,
            "No staged source file in the active workspace has this id",
            coded_refusal("not_found"),
        ),
        **validation_responses(
            coded_refusal("invalid_source_file_request"),
            *upload_options.STATION_PACKAGE_REFUSALS,
            coded_refusal("ambr_no_channels", message=TEXT),
        ),
    },
    dependencies=[Depends(require_workspace_technician)],
)
@limiter.limit(QUERY_LIMIT)
def list_source_file_ambr_channels(
    request: Request,
    source_file_id: UUID,
    actor: Principal = Depends(require_workspace_technician),
    db: Session = Depends(get_db),
) -> StationChannelsRead:
    """List the channels of a staged station ZIP and whether an upload of it takes each.

    Each core channel comes first, present or not, then each other channel a history
    member names. A channel an upload naming it would refuse carries that ``ambr_channel_*``
    code. A file that is not a station ZIP is refused with the ``ambr_*`` code the upload
    gives it.
    """
    row = visible_staged_file(db, active_workspace(actor).id, source_file_id)
    try:
        handle = (upload_endpoint.UPLOAD_STORAGE_DIR / row.file_path).open("rb")
    except FileNotFoundError as exc:
        raise NotVisible() from exc
    try:
        with handle, StationPackage(handle) as package:
            station, channels = station_channels(package)
    except AmbrRefusal as exc:
        raise upload_options.coded_refusal(exc) from exc
    return StationChannelsRead(
        id=row.id, station=station, channels=[_channel_read(channel) for channel in channels]
    )
