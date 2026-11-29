"""Whether a run holds a suspect or bad channel point once point overrides apply."""

from sqlalchemy import SmallInteger, and_, cast, exists, func, literal, or_, select, tuple_
from sqlalchemy.dialects.postgresql import ARRAY, array
from sqlalchemy.orm import aliased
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

_FLAGGED_CODES = [CHANNEL_QUALITY_CODES.index(quality) for quality in FLAGGED_QUALITIES]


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
    flagged_codes = cast(array(_FLAGGED_CODES), ARRAY(SmallInteger))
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
            and_(channel.quality.overlap(flagged_codes), stored_flagged > overridden_flagged),
            flagged_by_override,
        ),
    )
