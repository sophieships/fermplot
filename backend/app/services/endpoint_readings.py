"""Run-scoped reported values for samples with no time in this file."""

from collections.abc import Iterator
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Sample, SampleImport
from app.schemas.samples import EndpointReading

HEADER = (
    "sample_code",
    "name",
    "value",
    "unit",
    "quality",
    "data_source_id",
    "row_number",
    "field",
    "ineligibility_reason",
)


def readings_by_sample(db: Session, run_id: UUID) -> Iterator[tuple[UUID, EndpointReading]]:
    """Yield each untimed cell with its original sample and source address."""
    rows = db.execute(
        select(
            Sample.id,
            Sample.sample_code,
            SampleImport.data_source_id,
            SampleImport.endpoint_readings,
        )
        .join(SampleImport, SampleImport.sample_id == Sample.id)
        .where(Sample.run_id == run_id, SampleImport.endpoint_readings.is_not(None))
        .order_by(Sample.sample_code, SampleImport.data_source_id)
        .execution_options(yield_per=500)
    )
    try:
        for sample_id, sample, source, cells in rows:
            for cell in cells or ():
                yield sample_id, EndpointReading(sample_code=sample, data_source_id=source, **cell)
    finally:
        rows.close()


def readings(db: Session, run_id: UUID) -> Iterator[EndpointReading]:
    """Present source rows by their sample codes in the run view and CSV."""
    for _, row in readings_by_sample(db, run_id):
        yield row


def csv_rows(db: Session, run_id: UUID) -> Iterator[tuple[object, ...]]:
    """Stream all endpoint values, including those beyond the screen limit."""
    for row in readings(db, run_id):
        yield (
            row.sample_code,
            row.name,
            row.value,
            row.unit,
            row.quality,
            row.data_source_id,
            row.row_number,
            row.field,
            "sample_time_missing",
        )
