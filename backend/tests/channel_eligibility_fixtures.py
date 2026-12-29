"""Point-level unit-eligibility reasons read from stored measurement channels."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import MeasurementChannel
from app.services.stored_channel_eligibility import stored_channel_ineligibility


def channel_point_reasons(
    db: Session, run_id: UUID, unit_fingerprints
) -> dict[tuple[UUID, int], str | None]:
    """Return a run's unit-ineligibility reasons keyed by ``(segment_id, row_index)``."""
    db.expire_all()
    reasons: dict[tuple[UUID, int], str | None] = {}
    for channel in db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
    ):
        decided = stored_channel_ineligibility(channel, unit_fingerprints=unit_fingerprints)
        for row in channel.row_index:
            reasons[(channel.acquisition_source_segment_id, row)] = decided.at(row)
    return reasons
