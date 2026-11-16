"""Channel rows of an ingestion generation, built from the values its curated rows hold."""

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from uuid import UUID, uuid4

from sqlalchemy import Integer, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session

from app.db.bulk import insert_models_in_batches
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CHANNEL_VALUE_CONDITION_CODES,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    ValueCondition,
)
from app.services.scientific_eligibility import EVIDENCE_KEY, REVIEW_KEY

CHUNK_POINTS = 100_000

_FINITE = CHANNEL_VALUE_CONDITION_CODES.index(ValueCondition.FINITE)


def _channel_constants(point: Measurement, normalized: MeasurementNormalized) -> dict:
    metadata = point.measurement_metadata or {}
    return {
        "workspace_id": str(point.workspace_id),
        "run_id": str(point.run_id),
        "data_source_id": str(normalized.data_source_id),
        "acquisition_id": str(point.acquisition_id),
        "column_name": point.observation_origin["column_name"],
        "measurement_type_id": str(point.measurement_type_id),
        "measurement_type_version": point.measurement_type_version,
        "variable_name": metadata.get("variable_name"),
        "variable_display_name": metadata.get("variable_display_name"),
        "unit_symbol": metadata.get("unit_symbol"),
        "unit_id": point.unit_id,
        "source_unit_id": normalized.original_unit_id,
        "unit_resolution": normalized.unit_resolution,
        "unit_evidence": (normalized.norm_metadata or {}).get(EVIDENCE_KEY),
        "time_source": point.time_source,
        "timezone": point.timezone,
    }


def _chunks(points: list[tuple[Measurement, MeasurementNormalized]]):
    start = 0
    while start < len(points):
        end = min(start + CHUNK_POINTS, len(points))
        while end < len(points) and _row(points[end]) == _row(points[end - 1]):
            end += 1
        yield points[start:end]
        start = end


def _row(point: tuple[Measurement, MeasurementNormalized]) -> int:
    return point[0].observation_origin["row_index"]


def _channel_row(
    job_id: UUID,
    segment_id: UUID,
    chunk_no: int,
    constants: dict,
    points: list[tuple[Measurement, MeasurementNormalized]],
) -> MeasurementChannel:
    curated = [point for point, _ in points]
    times = [point.time_hours for point in curated]
    values = [point.value_numeric for point in curated]
    rows = [_row(point) for point in points]
    conditions = [
        CHANNEL_VALUE_CONDITION_CODES.index(ValueCondition(point.value_condition))
        for point in curated
    ]
    qualities = [CHANNEL_QUALITY_CODES.index(point.quality) for point in curated]
    stamps = [point.ts_utc for point in curated]
    flags = {
        str(row): normalized.validation_flags
        for row, (_, normalized) in zip(rows, points, strict=True)
        if normalized.validation_flags
    }
    reviews = {
        str(row): review
        for row, point in zip(rows, curated, strict=True)
        if (review := (point.measurement_metadata or {}).get(REVIEW_KEY))
    }
    finite = [
        (time, row, value)
        for time, row, value, condition in zip(times, rows, values, conditions, strict=True)
        if condition == _FINITE and value is not None and not math.isnan(value)
    ]
    finite_values = [value for _, _, value in finite]
    projected = constants["time_source"] == "projected"
    return MeasurementChannel(
        id=uuid4(),
        ingestion_job_id=job_id,
        acquisition_source_segment_id=segment_id,
        chunk_no=chunk_no,
        **constants,
        unit_review=reviews or None,
        time_hours=times,
        value=values,
        row_index=rows,
        ts_utc=None if projected or all(stamp is None for stamp in stamps) else stamps,
        quality=qualities if any(qualities) else None,
        value_condition=conditions if any(conditions) else None,
        flag_detail=flags or None,
        point_count=len(points),
        first_time_hours=min(times),
        last_time_hours=max(times),
        min_value=min(finite_values, default=None),
        max_value=max(finite_values, default=None),
        last_value=max(finite)[2] if finite else None,
    )


def write_generation_channels(
    db: Session,
    job_id: UUID,
    curated: Sequence[Measurement],
    normalized: Iterable[MeasurementNormalized],
) -> int:
    """Insert one channel row per segment and chunk of a generation's curated rows.

    Every curated row must name the normalized row it was built from. A chunk holds
    ``CHUNK_POINTS`` points, extended so a source row never straddles two chunks.

    Returns:
        The number of channel rows written.

    Raises:
        ValueError: When a value the channel row holds once varies among its points.
    """
    by_id = {row.id: row for row in normalized}
    segments: dict[UUID, list[tuple[Measurement, MeasurementNormalized]]] = defaultdict(list)
    for point in curated:
        segments[point.acquisition_source_segment_id].append(
            (point, by_id[point.normalized_measurement_id])
        )
    channels = []
    for segment_id, points in segments.items():
        points.sort(key=_row)
        constants = _channel_constants(*points[0])
        for point in points[1:]:
            varying = sorted(
                key for key, value in _channel_constants(*point).items()
                if value != constants[key]
            )
            if varying:
                raise ValueError(
                    f"Channel {constants['column_name']!r} of job {job_id} varies in "
                    f"{', '.join(varying)} at row {_row(point)}"
                )
        channels.extend(
            _channel_row(job_id, segment_id, chunk_no, constants, chunk)
            for chunk_no, chunk in enumerate(_chunks(points))
        )
    insert_models_in_batches(db, channels)
    return len(channels)


_AGREED_EVIDENCE = text(
    """
    UPDATE measurement_channels AS c SET unit_evidence = agreed.evidence
    FROM (
        SELECT n.job_id, n.acquisition_source_segment_id,
               (array_agg(n.norm_metadata -> :key))[1] AS evidence
        FROM measurements_normalized AS n
        JOIN measurements AS m ON m.normalized_measurement_id = n.id
        JOIN unnest(:jobs, :segments) AS touched(job_id, segment_id)
            ON touched.job_id = n.job_id
           AND touched.segment_id = n.acquisition_source_segment_id
        GROUP BY n.job_id, n.acquisition_source_segment_id
        HAVING count(DISTINCT n.norm_metadata -> :key) = 1
           AND count(*) = count(n.norm_metadata -> :key)
    ) AS agreed
    WHERE c.ingestion_job_id = agreed.job_id
      AND c.acquisition_source_segment_id = agreed.acquisition_source_segment_id
      AND c.unit_evidence IS DISTINCT FROM agreed.evidence
    """
).bindparams(
    bindparam("jobs", type_=ARRAY(PG_UUID(as_uuid=True))),
    bindparam("segments", type_=ARRAY(PG_UUID(as_uuid=True))),
)


def follow_restamped_evidence(db: Session, channels: Iterable[tuple[UUID, UUID]]) -> int:
    """Copy restamped unit evidence onto channel rows whose curated points all agree on it.

    ``channels`` names (ingestion job, acquisition source segment) pairs. A channel whose
    points still disagree, because a restamp has reached only some of them, keeps the
    evidence it has until the last of them is restamped.

    Returns:
        The number of channel rows updated.
    """
    pairs = sorted(set(channels))
    if not pairs:
        return 0
    return db.execute(
        _AGREED_EVIDENCE,
        {
            "key": EVIDENCE_KEY,
            "jobs": [job for job, _ in pairs],
            "segments": [segment for _, segment in pairs],
        },
    ).rowcount


_POINT_REVIEWS = text(
    """
    UPDATE measurement_channels AS c
    SET unit_review = coalesce(c.unit_review, '{}'::jsonb) || covered.reviews
    FROM (
        SELECT channel.id, jsonb_object_agg(reviewed.row_index::text, reviewed.review) AS reviews
        FROM unnest(:jobs, :segments, :rows, :reviews)
            AS reviewed(job_id, segment_id, row_index, review)
        JOIN measurement_channels AS channel
            ON channel.ingestion_job_id = reviewed.job_id
           AND channel.acquisition_source_segment_id = reviewed.segment_id
           AND reviewed.row_index = ANY(channel.row_index)
        GROUP BY channel.id
    ) AS covered
    WHERE c.id = covered.id
    """
).bindparams(
    bindparam("jobs", type_=ARRAY(PG_UUID(as_uuid=True))),
    bindparam("segments", type_=ARRAY(PG_UUID(as_uuid=True))),
    bindparam("rows", type_=ARRAY(Integer)),
    bindparam("reviews", type_=ARRAY(JSONB)),
)


def record_point_reviews(db: Session, points: Iterable[Measurement]) -> None:
    """Copy the unit review each curated point holds onto the channel row that stores it.

    ``unit_review`` maps a point's row index to its review document. Points the call
    does not name keep the reviews they have, and a point no channel row stores is
    skipped.
    """
    reviewed = [
        (point.ingestion_job_id, point.acquisition_source_segment_id, row_index, review)
        for point in points
        if point.acquisition_source_segment_id is not None
        and point.ingestion_job_id is not None
        and (row_index := (point.observation_origin or {}).get("row_index")) is not None
        and (review := (point.measurement_metadata or {}).get(REVIEW_KEY))
    ]
    if not reviewed:
        return
    jobs, segments, rows, reviews = zip(*reviewed, strict=True)
    db.execute(
        _POINT_REVIEWS,
        {
            "jobs": list(jobs),
            "segments": list(segments),
            "rows": list(rows),
            "reviews": list(reviews),
        },
    )
