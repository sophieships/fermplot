"""Selection of suspect or bad channel points and the runs that hold them."""

from uuid import UUID

import numpy as np
from sqlalchemy import SmallInteger, and_, cast, exists, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import ARRAY, array
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Exists

from app.core.quality import FLAGGED_QUALITIES
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CurationAction,
    MeasurementChannel,
    MeasurementPointOverride,
    Run,
)
from app.schemas.bioprocess import FlaggedPointCuration, FlaggedPointRead, FlaggedPointsResponse
from app.services.channel_fetch import fetch_stored_channels

_FLAGGED_CODES = [CHANNEL_QUALITY_CODES.index(quality) for quality in FLAGGED_QUALITIES]
_FLAGGED_STORED = MeasurementChannel.quality.overlap(
    cast(array(_FLAGGED_CODES), ARRAY(SmallInteger))
)


def _quality_overrides(
    channel: type[MeasurementChannel],
    override: type[MeasurementPointOverride],
    action: type[CurationAction],
) -> ColumnElement[bool]:
    """Applied overrides that set the quality of a point the channel holds."""
    return and_(
        override.workspace_id == channel.workspace_id,
        override.data_source_id == channel.data_source_id,
        override.column_name == channel.column_name,
        func.array_position(channel.row_index, override.row_index).is_not(None),
        override.quality.is_not(None),
        action.id == override.curation_action_id,
        action.status == "applied",
    )


def holds_flagged_point() -> Exists:
    """Whether a channel point of the run is suspect or bad once overrides apply.

    A point's quality is the one the latest applied override that set it left, else the
    stored one (``docs/contracts/measurement-rw.md``, "Point overrides"). A channel holds a
    flagged point when an override flags a point and no later one sets its quality again,
    or when it stores more flagged points than it has overridden ones among them.
    """
    channel = MeasurementChannel
    override, action = MeasurementPointOverride, CurationAction
    later, later_action = aliased(MeasurementPointOverride), aliased(CurationAction)
    flagged_by_override = exists().where(
        _quality_overrides(channel, override, action),
        override.quality.in_(FLAGGED_QUALITIES),
        ~exists().where(
            later.workspace_id == override.workspace_id,
            later.data_source_id == override.data_source_id,
            later.column_name == override.column_name,
            later.row_index == override.row_index,
            later.quality.is_not(None),
            later_action.id == later.curation_action_id,
            later_action.status == "applied",
            tuple_(later_action.created_at, later_action.id) > tuple_(action.created_at, action.id),
        ),
    )
    stored_flagged = sum(
        func.coalesce(
            func.cardinality(
                func.array_positions(channel.quality, cast(literal(code), SmallInteger))
            ),
            0,
        )
        for code in _FLAGGED_CODES
    )
    overridden_flagged = (
        select(func.count(func.distinct(override.row_index)))
        .where(
            _quality_overrides(channel, override, action),
            channel.quality[func.array_position(channel.row_index, override.row_index)].in_(
                _FLAGGED_CODES
            ),
        )
        .scalar_subquery()
    )
    return exists().where(
        channel.run_id == Run.id,
        channel.workspace_id == Run.workspace_id,
        or_(
            and_(_FLAGGED_STORED, stored_flagged > overridden_flagged),
            flagged_by_override,
        ),
    )


def list_flagged_points(
    db: Session,
    run: Run,
    *,
    limit: int,
    offset: int,
    data_source_id: UUID | None,
    column_name: str | None,
    row_index: int | None,
) -> FlaggedPointsResponse:
    """Read one stable page of the run's effective flags and their provenance."""
    channel = MeasurementChannel
    override, action = MeasurementPointOverride, CurationAction
    statement = select(channel.id).where(
        channel.run_id == run.id,
        channel.workspace_id == run.workspace_id,
        or_(
            _FLAGGED_STORED,
            exists().where(
                _quality_overrides(channel, override, action),
                override.quality.in_(FLAGGED_QUALITIES),
            ),
        ),
    )
    if data_source_id is not None:
        statement = statement.where(channel.data_source_id == data_source_id)
    if column_name is not None:
        statement = statement.where(channel.column_name == column_name)
    if row_index is not None:
        statement = statement.where(func.array_position(channel.row_index, row_index).is_not(None))
    candidates = db.scalars(statement).all()
    channels = fetch_stored_channels(
        db,
        run.workspace_id,
        run_ids=[run.id],
        channel_ids=candidates,
        include_quality_actions=True,
        include_source_value=False,
    )
    flagged_positions = []
    flagged_times = []
    for stored in channels:
        flagged = np.isin(stored.quality, _FLAGGED_CODES)
        if row_index is not None:
            flagged &= stored.row_index == row_index
        positions = np.flatnonzero(flagged)
        flagged_positions.append(positions)
        flagged_times.append(stored.time_hours[positions])
    sizes = [positions.size for positions in flagged_positions]
    total = sum(sizes)
    if offset >= total:
        return FlaggedPointsResponse(total=total, limit=limit, offset=offset, points=[])

    positions = np.concatenate(flagged_positions)
    times = np.concatenate(flagged_times)
    times[~np.isfinite(times)] = np.inf
    channel_indices = np.repeat(np.arange(len(channels), dtype=np.intp), sizes)
    metric_ranks = np.repeat([stored.metric_code_rank for stored in channels], sizes)
    order = np.lexsort((positions, channel_indices, times, metric_ranks))[offset : offset + limit]
    page = [
        (channels[index], position)
        for index, position in zip(channel_indices[order], positions[order], strict=True)
    ]
    details = {
        channel_id: flags
        for channel_id, flags in db.execute(
            select(channel.id, channel.flag_detail).where(
                channel.id.in_({stored.channel.id for stored, _ in page})
            )
        )
    }
    action_ids: set[UUID] = {
        action_id
        for stored, position in page
        if (action_id := stored.quality_action_ids.get(int(stored.row_index[position]))) is not None
    }
    actions = {
        row.id: FlaggedPointCuration(id=row.id, action_type=row.action_type, reason=row.reason)
        for row in db.scalars(
            select(action).where(action.workspace_id == run.workspace_id, action.id.in_(action_ids))
        )
    }
    points = []
    for stored, position in page:
        source_row = int(stored.row_index[position])
        action_id = stored.quality_action_ids.get(source_row)
        time_hours = float(stored.time_hours[position])
        points.append(
            FlaggedPointRead(
                data_source_id=stored.channel.data_source_id,
                column_name=stored.channel.column_name,
                row_index=source_row,
                metric_code=stored.metric_code,
                metric_name=stored.metric_name or stored.metric_code,
                unit=stored.unit,
                time_hours=time_hours if np.isfinite(time_hours) else None,
                value=None if stored.unavailable[position] else float(stored.value[position]),
                quality=CHANNEL_QUALITY_CODES[stored.quality[position]],
                validation_flags=(details[stored.channel.id] or {}).get(str(source_row), []),
                curation=actions[action_id] if action_id is not None else None,
            )
        )
    return FlaggedPointsResponse(total=total, limit=limit, offset=offset, points=points)
