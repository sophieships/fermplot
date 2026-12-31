"""Verify the browser's completed imports independently of the driver."""

from collections import defaultdict

from sqlalchemy import select

from app.core.digests import sha256_hex
from app.models.domain import (
    AssayResult,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Sample,
    Unit,
    Workspace,
)
from app.models.source_file_splits import SourceFileSplitSeries
from tests.proving_ground.generate import Point
from tests.proving_ground.imports import Check, compare

METRICS = {
    "glucose": "Glucose",
    "lactate_conc": "Lactate",
    "acetate_conc": "Acetate",
    "dry_cell_weight": "Dry Cell Weight",
    "product_concentration": "Product Concentration",
    "viability_percent": "Viability",
    "viable_cell_density": "Viable Cell Density",
    "ethanol_conc": "Ethanol",
    "agitation": "Agitation",
    "do": "DO",
    "ph": "pH",
    "feed_delivered": "Feed Delivered",
    "vessel_volume": "Vessel Volume",
    "o2_percent": "O2",
    "co2_percent": "CO2",
    "temperature": "Temperature",
}


def _channels(db, job_id, vessel):
    query = (
        select(MeasurementChannel, MeasurementType.code, Unit.symbol)
        .outerjoin(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
        .outerjoin(Unit, Unit.id == MeasurementChannel.source_unit_id)
        .where(MeasurementChannel.ingestion_job_id == job_id)
    )
    for channel, code, unit in db.execute(query):
        values = channel.source_value if channel.source_value is not None else channel.value
        for i, row in enumerate(channel.row_index):
            instant = channel.ts_utc[i] if channel.ts_utc else None
            yield Point(
                row=row + 1,
                column=0,
                vessel=vessel,
                metric=METRICS.get(code, code or channel.column_name),
                unit=unit or channel.unit_symbol,
                value=values[i],
                time=instant.isoformat() if instant else channel.time_hours[i],
            )


def _assays(db, job_id, vessel):
    query = (
        select(AssayResult, Sample, MeasurementType.code, Unit.symbol)
        .join(Sample, Sample.id == AssayResult.sample_id)
        .join(MeasurementType, MeasurementType.id == AssayResult.measurement_type_id)
        .outerjoin(Unit, Unit.id == AssayResult.unit_id)
        .where(AssayResult.ingestion_job_id == job_id)
    )
    for result, sample, code, unit in db.execute(query):
        metadata = result.result_metadata
        draw = (
            sample.sample_ts_utc.isoformat() if sample.sample_ts_utc else sample.sample_time_hours
        )
        yield Point(
            row=metadata["source_row_number"],
            column=0,
            vessel=vessel,
            metric=METRICS.get(code, code),
            sample=sample.sample_code,
            unit=unit,
            time=metadata.get("measured_at", draw),
            value=result.value_numeric,
        )


def stored(db, slug, folder, truth):
    query = (
        select(DataSource, IngestionJob, SourceFileSplitSeries.series)
        .join(Workspace, Workspace.id == DataSource.workspace_id)
        .join(IngestionJob, IngestionJob.data_source_id == DataSource.id)
        .outerjoin(SourceFileSplitSeries, SourceFileSplitSeries.data_source_id == DataSource.id)
        .where(Workspace.slug == slug, IngestionJob.status != "superseded")
    )
    sources = defaultdict(list)
    for source, job, series in db.execute(query):
        sources[source.checksum].append((source, job, series or "V01"))
    results = {}
    for file, expected in truth.readings.items():
        entries = sources[sha256_hex((folder / "files" / file).read_bytes())]
        statuses = {job.status for _, job, _ in entries}
        if statuses != {"completed"}:
            results[file] = Check(
                status=", ".join(sorted(statuses)) or "not imported", expected=len(expected)
            )
            continue
        actual = []
        unresolved = set()
        for source, job, vessel in entries:
            if source.source_kind == "assay":
                actual.extend(_assays(db, job.id, vessel))
            else:
                actual.extend(_channels(db, job.id, vessel))
                unresolved.update(
                    db.scalars(
                        select(MetricMapping.column_name).where(
                            MetricMapping.data_source_id == source.id,
                            MetricMapping.measurement_type_id.is_(None),
                        )
                    )
                )
        # Stored channels identify source rows and metrics, without a column ordinal.
        updates = {"column": 0}
        if entries[0][0].source_kind != "assay":
            updates["sample"] = None
        check = compare([p.model_copy(update=updates) for p in expected], actual)
        if unresolved and check.missing and not check.unexpected:
            check.status = "unresolved columns"
            check.unread_columns = sorted(unresolved)
        results[file] = check
    return results
