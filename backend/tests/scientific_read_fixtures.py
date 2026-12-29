"""Explicit source evidence for synthetic read fixtures authored by tests."""

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import delete, insert, select, text
from sqlalchemy.orm import Session, defer

from app.core.quality import ValidationFlag
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CHANNEL_VALUE_CONDITION_CODES,
    Acquisition,
    AcquisitionSourceSegment,
    AssayResult,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Run,
    Unit,
    ValueCondition,
    Workspace,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.acquisitions import ensure_source_segment
from app.services.measurement_channels import ChannelPoint, write_generation_channels
from app.services.scientific_catalog import unit_evidence_fingerprints


@dataclass
class FixtureReading:
    """One synthetic timeseries observation to seed into ``measurement_channels``."""

    run_id: UUID
    workspace_id: UUID
    measurement_type_id: UUID
    measurement_type_version: int = 1
    unit_id: UUID | None = None
    time_hours: float = 0.0
    ts_utc: datetime | None = None
    value_numeric: float | None = None
    value_text: str | None = None
    value_condition: str | None = None
    quality: str = "good"
    time_source: str | None = None
    timezone: str | None = None
    measurement_metadata: dict[str, Any] | None = None
    validation_flags: list[dict[str, Any]] | None = None
    original_unit_id: UUID | None = None
    original_value: float | None = None
    unit_resolution: str | None = None
    unit_evidence: dict[str, Any] | None = None
    unit_review: dict[str, Any] | None = None
    row_index: int | None = None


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


def insert_legacy_assay_projection(db: Session, alias: AssayResult) -> AssayResult:
    """Insert a pre-0084 timeseries-projected ``assay_results`` row for reader exclusion tests.

    ``trg_assay_acquisition`` rejects new ``source_cell`` assay rows since revision 0084,
    so tests verifying reader exclusion of legacy projection rows lift that trigger around
    the single synthetic insert.
    """
    db.execute(text("ALTER TABLE assay_results DISABLE TRIGGER trg_assay_acquisition"))
    try:
        db.add(alias)
        db.flush()
    finally:
        db.execute(text("ALTER TABLE assay_results ENABLE TRIGGER trg_assay_acquisition"))
    return alias


def unavailable_condition(value_numeric, value_text=None) -> str | None:
    """Name why a reading has no finite number, or None for a finite one."""
    if value_numeric is None:
        return "blank" if value_text is None else "invalid_lexical"
    if math.isnan(value_numeric):
        return "nan"
    if math.isinf(value_numeric):
        return "pos_inf" if value_numeric > 0 else "neg_inf"
    return None


def curated_measurement(
    run,
    metric,
    *,
    time_hours,
    value,
    quality,
    ts_utc=None,
    unit_id=None,
    **extra,
) -> FixtureReading:
    """Build one curated reading of metric on run, in the metric's default unit."""
    return FixtureReading(
        workspace_id=run.workspace_id,
        run_id=run.id,
        measurement_type_id=metric.id,
        measurement_type_version=metric.current_version,
        unit_id=metric.default_unit_id if unit_id is None else unit_id,
        time_hours=float(time_hours),
        ts_utc=ts_utc,
        value_numeric=value,
        value_condition=unavailable_condition(value),
        quality=quality,
        **extra,
    )


def stage_fixture_readings(db: Session, *readings: FixtureReading) -> None:
    """Stage synthetic readings on ``db`` for the next ``establish_scientific_read_fixture``."""
    db.info.setdefault("_fixture_readings", []).extend(readings)


def _point_review_at(channel: MeasurementChannel, row_index: int) -> dict[str, Any] | None:
    review = channel.unit_review
    if not isinstance(review, dict):
        return None
    for group in review.get("groups") or []:
        for first, last in group.get("rows") or []:
            if first <= row_index <= last:
                digests = group.get("manifest_digests") or []
                return {
                    "schema_version": 1,
                    "decision": group.get("decision"),
                    "metric_id": group.get("metric_id"),
                    "metric_version": group.get("metric_version"),
                    "unit_id": group.get("unit_id"),
                    "catalogue_fingerprint": group.get("catalogue_fingerprint"),
                    "manifest_digest": digests[0] if digests else None,
                }
    return None


def unpack_channel_points(channels: Sequence[MeasurementChannel]) -> list[ChannelPoint]:
    """Expand stored ``MeasurementChannel`` chunks back into ``ChannelPoint`` values."""
    points: list[ChannelPoint] = []
    for channel in sorted(channels, key=lambda row: row.chunk_no):
        n = channel.point_count
        qualities = channel.quality or [0] * n
        conditions = channel.value_condition or [0] * n
        stamps = channel.ts_utc or [None] * n
        source_values = channel.source_value or [None] * n
        flag_detail = channel.flag_detail or {}
        for i in range(n):
            row_idx = channel.row_index[i]
            condition = CHANNEL_VALUE_CONDITION_CODES[conditions[i]]
            raw_value = channel.value[i]
            value_numeric = (
                raw_value
                if condition == ValueCondition.FINITE and not math.isnan(raw_value)
                else None
            )
            points.append(
                ChannelPoint(
                    workspace_id=channel.workspace_id,
                    run_id=channel.run_id,
                    data_source_id=channel.data_source_id,
                    acquisition_id=channel.acquisition_id,
                    acquisition_source_segment_id=channel.acquisition_source_segment_id,
                    row_index=row_idx,
                    column_name=channel.column_name,
                    measurement_type_id=channel.measurement_type_id,
                    measurement_type_version=channel.measurement_type_version,
                    variable_name=channel.variable_name,
                    variable_display_name=channel.variable_display_name,
                    unit_symbol=channel.unit_symbol,
                    unit_id=channel.unit_id,
                    source_unit_id=channel.source_unit_id,
                    unit_resolution=channel.unit_resolution,
                    unit_evidence=channel.unit_evidence,
                    metric_mapping_id=channel.metric_mapping_id,
                    time_hours=channel.time_hours[i],
                    ts_utc=stamps[i],
                    time_source=channel.time_source,
                    timezone=channel.timezone,
                    value_numeric=value_numeric,
                    original_value=source_values[i],
                    value_condition=condition,
                    quality=CHANNEL_QUALITY_CODES[qualities[i]],
                    validation_flags=flag_detail.get(str(row_idx)),
                    unit_review=_point_review_at(channel, row_idx),
                )
            )
    return points


def _column_constants(row: FixtureReading) -> tuple:
    metadata = row.measurement_metadata or {}
    return (
        row.unit_id,
        metadata.get("variable_name"),
        metadata.get("variable_display_name"),
        metadata.get("unit_symbol"),
        row.time_source,
        row.timezone,
    )


def _channel_key(channel: MeasurementChannel) -> tuple:
    return (
        channel.unit_id,
        channel.variable_name,
        channel.variable_display_name,
        channel.unit_symbol,
        channel.time_source,
        channel.timezone,
    )


def _source(db: Session, source_id: UUID) -> DataSource:
    return db.get_one(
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


def _new_column(db: Session, source: DataSource, coordinate_frame: str, acquisition=None):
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
        coordinate_frame=cast(
            Literal["absolute_utc", "source_relative", "sample_collection"],
            coordinate_frame,
        ),
        acquisition_id=acquisition.id if acquisition is not None else None,
        declared_native_origin=acquisition.native_origin if acquisition is not None else None,
    )
    return segment, name


def _to_channel_point(
    row: FixtureReading,
    *,
    source_id: UUID,
    segment: AcquisitionSourceSegment,
    column_name: str,
    ordinal: int,
    catalogue: dict[str, str],
) -> ChannelPoint:
    metadata = row.measurement_metadata or {}
    condition = row.value_condition or unavailable_condition(row.value_numeric, row.value_text)
    if condition is None:
        condition = ValueCondition.FINITE
    value_numeric = (
        row.value_numeric
        if condition == ValueCondition.FINITE
        and row.value_numeric is not None
        and math.isfinite(row.value_numeric)
        else None
    )
    review = row.unit_review
    if review is None:
        review = metadata.get("scientific_unit_review")
    if review is None and str(row.measurement_type_id) in catalogue:
        review = {
            "schema_version": 1,
            "decision": "safe",
            "metric_id": str(row.measurement_type_id),
            "metric_version": row.measurement_type_version,
            "unit_id": str(row.unit_id) if row.unit_id is not None else None,
            "catalogue_fingerprint": catalogue[str(row.measurement_type_id)],
            "manifest_digest": "f" * 64,
        }
    source_unit_id = row.original_unit_id if row.original_unit_id is not None else row.unit_id
    unit_resolution = row.unit_resolution or ("resolved" if row.unit_id is not None else "absent")
    return ChannelPoint(
        workspace_id=row.workspace_id,
        run_id=row.run_id,
        data_source_id=source_id,
        acquisition_id=segment.acquisition_id,
        acquisition_source_segment_id=segment.id,
        row_index=row.row_index if row.row_index is not None else ordinal,
        column_name=column_name,
        measurement_type_id=row.measurement_type_id,
        measurement_type_version=row.measurement_type_version,
        variable_name=metadata.get("variable_name"),
        variable_display_name=metadata.get("variable_display_name"),
        unit_symbol=metadata.get("unit_symbol"),
        unit_id=row.unit_id,
        source_unit_id=source_unit_id,
        unit_resolution=unit_resolution,
        unit_evidence=row.unit_evidence,
        metric_mapping_id=None,
        time_hours=float(row.time_hours) if row.time_hours is not None else 0.0,
        ts_utc=row.ts_utc,
        time_source=row.time_source,
        timezone=row.timezone,
        value_numeric=value_numeric,
        original_value=row.original_value,
        value_condition=condition,
        quality=row.quality,
        validation_flags=cast(list[ValidationFlag] | None, row.validation_flags),
        unit_review=review,
    )


def establish_scientific_read_fixture(
    db: Session,
    *,
    run_ids: Sequence[UUID] | None = None,
    readings: Sequence[FixtureReading] | None = None,
    new_acquisition: bool = False,
    coordinate_frame: str = "absolute_utc",
    one_acquisition: bool = False,
    catalogue: dict[str, str] | None = None,
) -> list[MeasurementChannel]:
    """Declare synthetic fixture streams and write them directly to ``measurement_channels``.

    A reading authored without a unit is declared in the ratio unit ``1``, because no
    observation without a unit is admitted. Call only for deliberately authored test
    populations. The readings of one metric on one run share a source and an ingestion job,
    with one column per unit, variable label and time basis; an appended reading joins the
    earlier column it agrees with. ``one_acquisition`` attaches every new column of a
    metric to the acquisition of the first one.
    """
    if readings is None:
        assert run_ids is not None, "pass readings or run_ids with staged readings"
        target_runs = set(run_ids)
        staged: list[FixtureReading] = db.info.get("_fixture_readings", [])
        rows = [item for item in staged if item.run_id in target_runs]
        db.info["_fixture_readings"] = [item for item in staged if item.run_id not in target_runs]
    else:
        rows = list(readings)
        if run_ids is not None:
            target_runs = set(run_ids)
            rows = [item for item in rows if item.run_id in target_runs]
    if not rows:
        return []
    ratio = db.scalar(select(Unit.id).where(Unit.symbol == "1"))
    grouped: dict[tuple[UUID, UUID], list[FixtureReading]] = defaultdict(list)
    for row in rows:
        if row.unit_id is None:
            row.unit_id = ratio
        grouped[(row.run_id, row.measurement_type_id)].append(row)
    if catalogue is None:
        catalogue = unit_evidence_fingerprints(db)
    touched_jobs: set[UUID] = set()
    for (run_id, metric_id), observations in grouped.items():
        previous = (
            []
            if new_acquisition
            else db.scalars(
                select(MeasurementChannel)
                .where(
                    MeasurementChannel.run_id == run_id,
                    MeasurementChannel.measurement_type_id == metric_id,
                )
                .order_by(
                    MeasurementChannel.acquisition_source_segment_id,
                    MeasurementChannel.chunk_no,
                )
            ).all()
        )
        known: dict[tuple, tuple[UUID, str]] = {}
        existing_by_segment: dict[UUID, list[MeasurementChannel]] = defaultdict(list)
        if previous:
            assert len({ch.ingestion_job_id for ch in previous}) == 1
            first = db.get_one(AcquisitionSourceSegment, previous[0].acquisition_source_segment_id)
            source = _source(db, first.data_source_id)
            job_id = previous[0].ingestion_job_id
            frame = db.get_one(Acquisition, first.acquisition_id).native_origin["kind"]
            for ch in previous:
                known.setdefault(
                    _channel_key(ch), (ch.acquisition_source_segment_id, ch.column_name)
                )
                existing_by_segment[ch.acquisition_source_segment_id].append(ch)
            origin_offset = max(max(ch.row_index) for ch in previous) + 1
        else:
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
        by_column: dict[tuple, list[FixtureReading]] = defaultdict(list)
        for row in observations:
            by_column[_column_constants(row)].append(row)
        ordinal = origin_offset
        shared = None
        new_points_by_segment: dict[UUID, list[ChannelPoint]] = defaultdict(list)
        for constants, column_rows in by_column.items():
            if constants in known:
                segment_id, column_name = known[constants]
                segment = db.get_one(AcquisitionSourceSegment, segment_id)
            else:
                segment, column_name = _new_column(db, source, frame, shared)
                if one_acquisition and shared is None:
                    shared = db.get(Acquisition, segment.acquisition_id)
            for row in column_rows:
                new_points_by_segment[segment.id].append(
                    _to_channel_point(
                        row,
                        source_id=source.id,
                        segment=segment,
                        column_name=column_name,
                        ordinal=ordinal,
                        catalogue=catalogue,
                    )
                )
                ordinal += 1
        for segment_id, added in new_points_by_segment.items():
            prior_chunks = existing_by_segment.get(segment_id)
            if prior_chunks:
                combined = unpack_channel_points(prior_chunks) + added
                db.execute(
                    delete(MeasurementChannel)
                    .where(
                        MeasurementChannel.ingestion_job_id == job_id,
                        MeasurementChannel.acquisition_source_segment_id == segment_id,
                    )
                    .execution_options(synchronize_session=False)
                )
                write_generation_channels(db, job_id, combined)
            else:
                write_generation_channels(db, job_id, added)
        touched_jobs.add(job_id)
    return list(
        db.scalars(
            select(MeasurementChannel)
            .where(MeasurementChannel.ingestion_job_id.in_(touched_jobs))
            .order_by(
                MeasurementChannel.acquisition_source_segment_id,
                MeasurementChannel.chunk_no,
            )
        ).all()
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
        establish_scientific_read_fixture(
            db,
            readings=[
                FixtureReading(
                    workspace_id=workspace_id,
                    run_id=run_id,
                    measurement_type_id=metric_id,
                    measurement_type_version=1,
                    unit_id=unit_id,
                    time_hours=0.0,
                    quality="good",
                    value_numeric=1.0,
                )
            ],
        )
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
