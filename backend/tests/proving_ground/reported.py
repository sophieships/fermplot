"""Read source-only channels independently of the normalized metric catalog."""

from sqlalchemy import select

from app.models.domain import AcquisitionSourceSegment, MeasurementChannel
from scripts.synth_data.run_table import split_unit
from tests.proving_ground.generate import Point


def source_rows(db, sources):
    return {
        segment: int(row)
        for segment, row in db.execute(
            select(
                AcquisitionSourceSegment.id,
                AcquisitionSourceSegment.segment_metadata["channel_descriptor"][
                    "source_row"
                ].astext,
            ).where(AcquisitionSourceSegment.data_source_id.in_(sources))
        )
        if row
    }


def reported(db, job, source, check, vessel, samples, across, unused, clocks):
    # Reported channels have no catalog mapping. Compare the source numbers and units as-is.
    query = select(MeasurementChannel).where(
        MeasurementChannel.ingestion_job_id == job.id,
        MeasurementChannel.measurement_type_id.is_(None),
    )
    for channel in db.scalars(query):
        unused.pop(channel.id, None)
        if channel.run_id != source.run_id or channel.data_source_id != source.id:
            check.problems.append(f"Channel in wrong run for {vessel}")
        name = channel.column_name.split(" / ")[-1]
        unit = channel.unit_symbol
        if unit:
            name = name.removesuffix(f" [{unit}]")
        label = split_unit(name)[0]
        check.reported[label] = label + " · As reported"
        check.friction.append(f"{channel.column_name} shown as reported")
        for i, index in enumerate(channel.row_index):
            row = across.get(channel.acquisition_source_segment_id, index + 1)
            if row in clocks and (not channel.ts_utc or channel.ts_utc[i] != clocks[row]):
                check.problems.append(f"Timestamp mismatch at row {row}")
            yield Point(
                row=row,
                column=0,
                vessel=vessel,
                metric=label,
                unit=channel.unit_symbol,
                value=channel.value[i],
                sample=samples.get(str(index)),
                time=channel.time_hours[i],
            )
