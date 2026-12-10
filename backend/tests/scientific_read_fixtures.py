"""Explicit source evidence for synthetic read fixtures authored by tests."""

import math
from collections import defaultdict
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import delete, insert, inspect, select
from sqlalchemy.orm import Session, defer, make_transient

from app.db.bulk import insert_models_in_batches
from app.models.domain import (
    Acquisition,
    AcquisitionSourceSegment,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    Run,
    Unit,
    Workspace,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.acquisitions import ensure_source_segment, source_cell_origin
from app.services.measurement_channels import write_generation_channels
from app.services.scientific_catalog import unit_evidence_fingerprints


def legacy_manual_acquisition(db: Session, *, run: Run, entry_id: UUID) -> Acquisition:
    """Store a historical manual entry with its original per-entry acquisition."""
    acquisition = Acquisition(
        id=uuid4(),
        workspace_id=run.workspace_id,
        run_id=run.id,
        source_kind="assay",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "manual_entry", "entry_id": str(entry_id)},
    )
    db.add(acquisition)
    db.flush()
    return acquisition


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


def _channels_at_head(db) -> bool:
    tables = inspect(db.connection())
    if not tables.has_table("measurement_channels"):
        return False
    present = {column["name"] for column in tables.get_columns("measurement_channels")}
    return set(MeasurementChannel.__table__.columns.keys()) <= present


def _rewrite_generation_channels(db, generations) -> None:
    """Replace the channel rows of each (ingestion job, segment) with the writer's rows now.

    The rows are built by ``write_generation_channels`` from every curated row of the
    generation, so a batch appended to an earlier generation joins its channel rows.
    Migration tests seed at revisions before the channel table matches the model, where
    this writes nothing. A column no ingestion gives has no channel form and gets no
    rows: one holding an infinity, which only a test that drops the curated storage
    constraint can author, or one holding two versions of its metric, since a generation
    normalizes a metric under one version.
    """
    if not generations or not _channels_at_head(db):
        return
    for job_id, segment_id in sorted(generations):
        db.execute(
            delete(MeasurementChannel)
            .where(
                MeasurementChannel.ingestion_job_id == job_id,
                MeasurementChannel.acquisition_source_segment_id == segment_id,
            )
            .execution_options(synchronize_session=False)
        )
        curated = db.scalars(
            select(Measurement).where(
                Measurement.ingestion_job_id == job_id,
                Measurement.acquisition_source_segment_id == segment_id,
            )
        ).all()
        if len({point.measurement_type_version for point in curated}) > 1 or any(
            point.value_numeric is not None and math.isinf(point.value_numeric) for point in curated
        ):
            continue
        normalized = db.scalars(
            select(MeasurementNormalized).where(
                MeasurementNormalized.id.in_([point.normalized_measurement_id for point in curated])
            )
        ).all()
        write_generation_channels(db, job_id, curated, normalized)


def _column_constants(row) -> tuple:
    metadata = row.measurement_metadata or {}
    return (
        row.unit_id,
        metadata.get("variable_name"),
        metadata.get("variable_display_name"),
        metadata.get("unit_symbol"),
        row.time_source,
        row.timezone,
    )


def _source(db, source_id):
    return db.get(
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


def _new_column(db, source, coordinate_frame, acquisition=None):
    taken = set(
        db.scalars(
            select(AcquisitionSourceSegment.channel_key).where(
                AcquisitionSourceSegment.data_source_id == source.id
            )
        )
    )
    name = "fixture_probe"
    suffix = 1
    while name in taken:
        suffix += 1
        name = f"fixture_probe_{suffix}"
    segment = ensure_source_segment(
        db,
        source,
        channel_key=name,
        channel_kind="parser_column",
        coordinate_frame=coordinate_frame,
        acquisition_id=acquisition.id if acquisition is not None else None,
        declared_native_origin=acquisition.native_origin if acquisition is not None else None,
    )
    return segment, name


def establish_scientific_read_fixture(
    db,
    *,
    run_ids,
    new_acquisition=False,
    coordinate_frame="absolute_utc",
    one_acquisition=False,
    catalogue=None,
):
    """Declare synthetic fixture streams and their units.

    A row authored without a unit is declared in the ratio unit ``1``, because no row
    without a unit is admitted. Call only for deliberately authored test populations.
    This is neither a historical evidence inference nor a product repair path: the
    fixture itself supplies the truth.
    Metricless rows are deliberately left unresolved so metadata never proves identity.
    The rows of one metric on one run share a source and an ingestion job, with one
    column per unit, variable label and time basis, as ingestion gives
    them; an appended row joins the earlier column it agrees with. Every declared row is
    also written to channel rows, with its unit review. ``one_acquisition`` attaches every
    new column of a metric to the acquisition of the first one.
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
    if catalogue is None:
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
        known = {}
        if previous:
            assert len({row.ingestion_job_id for row in previous}) == 1
            first = db.get_one(AcquisitionSourceSegment, previous[0].acquisition_source_segment_id)
            source = _source(db, first.data_source_id)
            job_id = previous[0].ingestion_job_id
            frame = db.get_one(Acquisition, first.acquisition_id).native_origin["kind"]
            for row in previous:
                known.setdefault(
                    _column_constants(row),
                    (row.acquisition_source_segment_id, row.observation_origin["column_name"]),
                )
            origin_offset = max(row.observation_origin["row_index"] for row in previous) + 1
        else:
            # Core inserts name only these columns and the load defers the later ones, so the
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
            source = _source(db, source_id)
            frame = coordinate_frame
            job_id = uuid4()
            db.execute(
                insert(IngestionJob).values(
                    id=job_id,
                    data_source_id=source.id,
                    status="completed",
                    completed_at=datetime.now(timezone.utc),
                )
            )
            origin_offset = 0
        by_column = defaultdict(list)
        for row in observations:
            by_column[_column_constants(row)].append(row)
        lineage = []
        raws = []
        ordinal = origin_offset
        shared = None
        for constants, column_rows in by_column.items():
            if constants in known:
                segment_id, column_name = known[constants]
                segment = db.get_one(AcquisitionSourceSegment, segment_id)
            else:
                segment, column_name = _new_column(db, source, frame, shared)
                if one_acquisition and shared is None:
                    shared = db.get(Acquisition, segment.acquisition_id)
            for row in column_rows:
                raw_id, normalized_id = uuid4(), uuid4()
                raws.append(
                    MeasurementRaw(
                        id=raw_id,
                        job_id=job_id,
                        data_source_id=source.id,
                        acquisition_id=segment.acquisition_id,
                        acquisition_source_segment_id=segment.id,
                        row_index=ordinal,
                        column_name=column_name,
                        time_hours=row.time_hours,
                        ts_utc=row.ts_utc,
                        value_numeric=row.value_numeric
                        if row.value_numeric is None or math.isfinite(row.value_numeric)
                        else None,
                        value_condition=unavailable_condition(row.value_numeric, row.value_text),
                        value_raw=row.value_text,
                    )
                )
                lineage.append((row, ordinal, segment, column_name, raw_id, normalized_id))
                ordinal += 1
        insert_models_in_batches(db, raws)
        normalized = []
        for row, _ordinal, segment, _column_name, raw_id, normalized_id in lineage:
            normalized.append(
                MeasurementNormalized(
                    id=normalized_id,
                    raw_measurement_id=raw_id,
                    job_id=job_id,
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
        for row, ordinal, segment, column_name, _raw_id, normalized_id in lineage:
            row.normalized_measurement_id = normalized_id
            row.ingestion_job_id = job_id
            row.acquisition_id = segment.acquisition_id
            row.acquisition_source_segment_id = segment.id
            row.observation_origin = source_cell_origin(source.id, ordinal, column_name)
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
    _rewrite_generation_channels(
        db, {(row.ingestion_job_id, row.acquisition_source_segment_id) for row in rows}
    )


def seed_revision_zero_run(engine) -> tuple[UUID, UUID, UUID]:
    """Create one revision-zero run with one plot-visible measurement."""
    workspace_id = uuid4()
    run_id = uuid4()
    metric_id = uuid4()
    unit_id = uuid4()
    with Session(engine) as db:
        db.add(Unit(id=unit_id, symbol="race", name="Snapshot unit", unit_type="concentration"))
        db.flush()
        db.add_all(
            [
                Workspace(
                    id=workspace_id,
                    slug=f"snapshot-race-{workspace_id.hex}",
                    name="Snapshot race tests",
                ),
                MeasurementType(
                    id=metric_id,
                    code="snapshot_race_metric",
                    name="Snapshot race metric",
                    default_unit_id=unit_id,
                    current_version=1,
                ),
            ]
        )
        db.flush()
        db.add(
            Run(
                id=run_id,
                workspace_id=workspace_id,
                name="Snapshot race run",
                status="completed",
                data_revision=0,
            )
        )
        db.flush()
        db.add(
            Measurement(
                id=uuid4(),
                workspace_id=workspace_id,
                run_id=run_id,
                measurement_type_id=metric_id,
                measurement_type_version=1,
                unit_id=unit_id,
                time_hours=0.0,
                quality="good",
                value_numeric=1.0,
            )
        )
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run_id])
        db.commit()
    return workspace_id, run_id, metric_id


def revision_zero_viewer(workspace_id: UUID) -> Principal:
    """Build a viewer whose active workspace owns the race fixture."""
    workspace = WorkspaceAccess(
        id=workspace_id,
        slug=f"snapshot-race-{workspace_id.hex}",
        name="Snapshot race tests",
        role="viewer",
    )
    return Principal(
        id=uuid4(),
        display_name="Snapshot race viewer",
        principal_type="user",
        roles=["viewer"],
        workspaces=[workspace],
        active_workspace=workspace,
    )
