"""Channel rows rebuilt from stored rows, and point reasons read from both stores."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementChannel, MeasurementNormalized
from app.services.measurement_channels import write_generation_channels
from app.services.scientific_eligibility import measurement_ineligibility_reason
from app.services.stored_channel_eligibility import stored_channel_ineligibility


def rewrite_run_channels(db: Session, run_id: UUID) -> None:
    """Replace a run's channel rows with the ones its curated and normalized rows give now."""
    db.flush()
    db.expire_all()
    db.query(MeasurementChannel).filter(MeasurementChannel.run_id == run_id).delete()
    curated = db.scalars(select(Measurement).where(Measurement.run_id == run_id)).all()
    by_job: dict[UUID, list[Measurement]] = {}
    for point in curated:
        by_job.setdefault(point.ingestion_job_id, []).append(point)
    for job_id, points in by_job.items():
        normalized = db.scalars(select(MeasurementNormalized).where(
            MeasurementNormalized.id.in_([point.normalized_measurement_id for point in points])
        )).all()
        write_generation_channels(db, job_id, points, normalized)
    db.flush()


def point_reasons(db: Session, run_id: UUID, unit_fingerprints) -> tuple[dict, dict]:
    """Return a run's unit-ineligibility reasons as its channel rows and its row tables give them.

    Each side maps ``(segment id, row index)`` to the point's reason.
    """
    db.expire_all()
    stored = {}
    for channel in db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)
    ):
        decided = stored_channel_ineligibility(channel, unit_fingerprints=unit_fingerprints)
        for row in channel.row_index:
            stored[(channel.acquisition_source_segment_id, row)] = decided.at(row)
    rows = {
        (point.acquisition_source_segment_id, point.observation_origin["row_index"]): reason
        for point, reason in db.execute(
            select(Measurement, measurement_ineligibility_reason(
                Measurement, MeasurementNormalized, unit_fingerprints=unit_fingerprints,
            ))
            .outerjoin(
                MeasurementNormalized,
                MeasurementNormalized.id == Measurement.normalized_measurement_id,
            )
            .where(Measurement.run_id == run_id)
        ).all()
    }
    return stored, rows
