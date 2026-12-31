"""Resolve note pins against the run's current measurement channels."""

from uuid import UUID

from sqlalchemy import Select, Update, func, select, update

from app.models.domain import MeasurementChannel, Note


def point_hours(note: Note | type[Note]) -> Select[float]:
    channel = MeasurementChannel
    position = func.array_position(channel.row_index, note.row_index)
    return select(channel.time_hours[position]).where(
        channel.workspace_id == note.workspace_id,
        channel.run_id == note.run_id,
        channel.data_source_id == note.data_source_id,
        channel.column_name == note.column_name,
        position.is_not(None),
    )


def rebase_time_pins(run_id: UUID, shift: float) -> Update:
    """Only timestamped readings fix an elapsed pin to an instant. An assay file alone cannot."""
    timestamped = select(MeasurementChannel.id).where(
        MeasurementChannel.run_id == run_id, MeasurementChannel.ts_utc.is_not(None)
    )
    return (
        update(Note)
        .where(Note.run_id == run_id, Note.time_hours.is_not(None), timestamped.exists())
        .values(time_hours=Note.time_hours + shift)
    )
