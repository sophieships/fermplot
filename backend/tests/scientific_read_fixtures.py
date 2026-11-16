"""Explicit source evidence for synthetic read fixtures authored by tests."""

import math
from collections import defaultdict
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import delete, insert, inspect, select
from sqlalchemy.orm import defer, make_transient

from app.db.bulk import insert_models_in_batches
from app.models.domain import (
    AcquisitionSourceSegment,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    Unit,
)
from app.services.acquisitions import ensure_source_segment, source_cell_origin
from app.services.scientific_catalog import unit_evidence_fingerprints


def unavailable_condition(value_numeric, value_text=None) -> str | None:
    """Name why a reading has no finite number, or None for a finite one."""
    # A finite row leaves the column to its server default so the fixture still loads at
    # migration revisions before the column exists.
    if value_numeric is None:
        return "blank" if value_text is None else "invalid_lexical"
    if math.isnan(value_numeric):
        return "nan"
    if math.isinf(value_numeric):
        return "pos_inf" if value_numeric > 0 else "neg_inf"
    return None


def curated_measurement(run, metric, *, time_hours, value, quality, ts_utc=None):
    """Build one curated reading of metric on run, in the metric's default unit."""
    return Measurement(
        id=uuid4(),
        workspace_id=run.workspace_id,
        run_id=run.id,
        measurement_type_id=metric.id,
        measurement_type_version=metric.current_version,
        unit_id=metric.default_unit_id,
        time_hours=time_hours,
        ts_utc=ts_utc,
        value_numeric=value,
        value_condition=unavailable_condition(value),
        quality=quality,
    )


def establish_scientific_read_fixture(
    db, *, run_ids, new_acquisition=False, coordinate_frame="absolute_utc"
):
    """Declare synthetic fixture streams and their units.

    A row authored without a unit is declared in the ratio unit ``1``, because no row
    without a unit is admitted. Call only for deliberately authored test populations.
    This is neither a historical evidence inference nor a product repair path: the
    fixture itself supplies the truth.
    Metricless rows are deliberately left unresolved so metadata never proves identity.
    """
    unevidenced = (
        Measurement.run_id.in_(run_ids),
        Measurement.acquisition_id.is_(None),
        Measurement.measurement_type_id.isnot(None),
    )
    # Migration tests seed this fixture at revisions before the curated condition exists;
    # at head the loaded condition must travel with the row into its re-insert. Inspecting
    # on the session's own connection keeps a caller's table lock from blocking the lookup.
    columns = {column["name"] for column in inspect(db.connection()).get_columns("measurements")}
    load = [] if "value_condition" in columns else [defer(Measurement.value_condition)]
    rows = db.scalars(
        select(Measurement).where(*unevidenced).options(*load).order_by(Measurement.id)
    ).all()
    for row in rows:
        db.expunge(row)
        make_transient(row)
    db.execute(delete(Measurement).where(*unevidenced).execution_options(synchronize_session=False))
    for row in rows:
        if row.value_json is None:
            del row.value_json
    ratio = db.scalar(select(Unit.id).where(Unit.symbol == "1"))
    grouped = defaultdict(list)
    for row in rows:
        if row.unit_id is None:
            row.unit_id = ratio
        grouped[(row.run_id, row.measurement_type_id)].append(row)
    catalogue = unit_evidence_fingerprints(db)
    for (run_id, _metric_id), observations in grouped.items():
        previous = (
            []
            if new_acquisition
            else db.scalars(
                select(Measurement)
                .where(
                    Measurement.run_id == run_id,
                    Measurement.measurement_type_id == _metric_id,
                    Measurement.acquisition_id.isnot(None),
                )
                .options(*load)
            ).all()
        )
        if previous:
            assert len({row.acquisition_id for row in previous}) == 1
            segment = db.get(AcquisitionSourceSegment, previous[0].acquisition_source_segment_id)
            source = db.get(
                DataSource,
                segment.data_source_id,
                options=[
                    defer(DataSource.interpretation_options),
                    defer(DataSource.source_profile_revision_id),
                    defer(DataSource.channel_rules_revision_id),
                    defer(DataSource.layout_signature),
                    defer(DataSource.layout_fingerprint),
                ],
            )
            job = db.get(IngestionJob, previous[0].ingestion_job_id)
            origin_offset = max(row.observation_origin["row_index"] for row in previous) + 1
        else:
            # A Core insert names only these columns and the load defers the later ones, so the
            # fixture still loads at migration revisions before they exist.
            source_id = uuid4()
            db.execute(
                insert(DataSource).values(
                    id=source_id,
                    workspace_id=observations[0].workspace_id,
                    run_id=run_id,
                    source_kind="timeseries",
                    source_type="csv_upload",
                    origin_provenance="relative_frame"
                    if coordinate_frame == "source_relative"
                    else None,
                )
            )
            source = db.get(
                DataSource,
                source_id,
                options=[
                    defer(DataSource.interpretation_options),
                    defer(DataSource.source_profile_revision_id),
                    defer(DataSource.channel_rules_revision_id),
                    defer(DataSource.layout_signature),
                    defer(DataSource.layout_fingerprint),
                ],
            )
            segment = ensure_source_segment(
                db,
                source,
                channel_key="fixture_probe",
                channel_kind="parser_column",
                coordinate_frame=coordinate_frame,
            )
            job = IngestionJob(
                id=uuid4(),
                data_source_id=source.id,
                status="completed",
                completed_at=datetime.now(timezone.utc),
            )
            db.add(job)
            db.flush()
            origin_offset = 0
        lineage = []
        raws = []
        for ordinal, row in enumerate(observations, start=origin_offset):
            raw_id, normalized_id = uuid4(), uuid4()
            raws.append(
                MeasurementRaw(
                    id=raw_id,
                    job_id=job.id,
                    data_source_id=source.id,
                    acquisition_id=segment.acquisition_id,
                    acquisition_source_segment_id=segment.id,
                    row_index=ordinal,
                    column_name="fixture_probe",
                    time_hours=row.time_hours,
                    ts_utc=row.ts_utc,
                    value_numeric=row.value_numeric
                    if row.value_numeric is None or math.isfinite(row.value_numeric)
                    else None,
                    value_condition=unavailable_condition(row.value_numeric, row.value_text),
                    value_raw=row.value_text,
                )
            )
            lineage.append((row, ordinal, raw_id, normalized_id))
        insert_models_in_batches(db, raws)
        normalized = []
        for row, _ordinal, raw_id, normalized_id in lineage:
            normalized.append(
                MeasurementNormalized(
                    id=normalized_id,
                    raw_measurement_id=raw_id,
                    job_id=job.id,
                    data_source_id=source.id,
                    acquisition_id=segment.acquisition_id,
                    acquisition_source_segment_id=segment.id,
                    measurement_type_id=row.measurement_type_id,
                    measurement_type_version=row.measurement_type_version,
                    original_unit_id=row.unit_id,
                    unit_id=row.unit_id,
                    unit_resolution="resolved" if row.unit_id is not None else "absent",
                    time_hours=row.time_hours if row.time_hours is not None else 0,
                    ts_utc=row.ts_utc,
                    value_numeric=row.value_numeric
                    if row.value_numeric is None or math.isfinite(row.value_numeric)
                    else None,
                    value_text=row.value_text,
                    value_condition=unavailable_condition(row.value_numeric, row.value_text),
                    quality=row.quality,
                )
            )
        insert_models_in_batches(db, normalized)
        for row, ordinal, _raw_id, normalized_id in lineage:
            row.normalized_measurement_id = normalized_id
            row.ingestion_job_id = job.id
            row.acquisition_id = segment.acquisition_id
            row.acquisition_source_segment_id = segment.id
            row.observation_origin = source_cell_origin(source.id, ordinal, "fixture_probe")
            row.measurement_metadata = {
                **(row.measurement_metadata or {}),
                "scientific_unit_review": {
                    "schema_version": 1,
                    "decision": "safe",
                    "normalized_id": str(normalized_id),
                    "metric_id": str(row.measurement_type_id),
                    "metric_version": row.measurement_type_version,
                    "unit_id": str(row.unit_id) if row.unit_id is not None else None,
                    "catalogue_fingerprint": catalogue[str(row.measurement_type_id)],
                    "manifest_digest": "f" * 64,
                },
            }
    insert_models_in_batches(db, rows)
