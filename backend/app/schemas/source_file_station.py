"""The channels of a staged ambr250 station ZIP, as an upload of it would take them."""

from uuid import UUID

from app.schemas.common import Closed, ResponseModel


class StationChannelRead(Closed, ResponseModel):
    """A channel the station names, or a core channel it lacks, and whether an upload takes it.

    ``code`` is the ``ambr_channel_*`` refusal an upload naming the channel gets, null when
    it imports. ``default`` marks the channels an upload that names none takes.
    """

    variable_key: str
    name: str | None
    units: str | None
    role: str | None
    mode: str | None
    datatype: str | None
    code: str | None
    default: bool


class StationChannelsRead(Closed, ResponseModel):
    """A staged station ZIP's station and its channels, the core channels first."""

    id: UUID
    station: str
    channels: list[StationChannelRead]
