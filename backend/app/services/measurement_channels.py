"""Channel rows of an ingestion generation, built from the values its curated rows hold."""

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from uuid import UUID, uuid4

from sqlalchemy import bindparam, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import ARRAY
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
        "metric_mapping_id": normalized.metric_mapping_id,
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
        row: review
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
    unit, source_unit = constants["unit_id"], constants["source_unit_id"]
    converted = unit is not None and source_unit is not None and unit != source_unit
    return MeasurementChannel(
        id=uuid4(),
        ingestion_job_id=job_id,
        acquisition_source_segment_id=segment_id,
        chunk_no=chunk_no,
        **constants,
        unit_review=with_point_reviews(None, reviews, rows),
        time_hours=times,
        value=values,
        source_value=[normalized.original_value for _, normalized in points]
        if converted
        else None,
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
    ``CHUNK_POINTS`` points, extended so a source row never straddles two chunks. A channel
    whose source unit differs from its canonical unit also holds the value each normalized
    row kept from before normalization.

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
            varying = [
                f"{key} ({constants[key]!r} and {value!r})"
                for key, value in sorted(_channel_constants(*point).items())
                if value != constants[key]
            ]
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


_POINT_ONLY = ("schema_version", "normalized_id", "manifest_digest")
_GROUP_ONLY = ("manifest_digests", "rows")


def _content_key(document: Mapping, left_out: tuple[str, ...]) -> tuple:
    return tuple(sorted((key, value) for key, value in document.items() if key not in left_out))


def _without_rows(ranges: list[list[int]], rows: list[int]) -> list[list[int]]:
    kept = []
    for first, last in ranges:
        start = first
        for row in rows[bisect_left(rows, first):bisect_right(rows, last)]:
            if row > start:
                kept.append([start, row - 1])
            start = row + 1
        if start <= last:
            kept.append([start, last])
    return kept


def _merged_ranges(ranges: list[list[int]], held: Sequence[int]) -> list[list[int]]:
    merged: list[list[int]] = []
    for first, last in sorted(ranges):
        start, end = bisect_left(held, first), bisect_right(held, last)
        if start == end:
            continue
        if merged and bisect_right(held, merged[-1][1]) >= start:
            merged[-1][1] = max(merged[-1][1], held[end - 1])
        else:
            merged.append([held[start], held[end - 1]])
    return merged


def with_point_reviews(
    stored: Mapping | None, reviews: Mapping[int, Mapping], held: Sequence[int]
) -> dict | None:
    """Return a channel's ``unit_review`` once the points in ``reviews`` hold their documents.

    ``reviews`` maps a row index to the review document its curated row holds, and
    ``held`` is the channel's row indices in ascending order. Points that share every
    field but ``normalized_id`` and ``manifest_digest`` form one group, which keeps their
    row-index ranges and each digest once, in the order first seen. A range starts and
    ends on a row the channel holds and spans the rows it lacks, so two ranges of a group
    stay apart only where a point between them is in another state. A point leaves the
    group an earlier review put it in, and a group left without points is dropped. Groups
    are ordered by their first row index.
    """
    named = sorted(reviews)
    groups: dict[tuple, dict] = {}
    for group in (stored or {}).get("groups", []):
        rows = _without_rows(group["rows"], named)
        if rows:
            groups[_content_key(group, _GROUP_ONLY)] = {
                **group, "manifest_digests": list(group["manifest_digests"]), "rows": rows,
            }
    for row, review in reviews.items():
        group = groups.setdefault(
            _content_key(review, _POINT_ONLY),
            {
                **{key: value for key, value in review.items() if key not in _POINT_ONLY},
                "manifest_digests": [],
                "rows": [],
            },
        )
        digest = review.get("manifest_digest")
        if digest not in group["manifest_digests"]:
            group["manifest_digests"].append(digest)
        group["rows"].append([row, row])
    for group in groups.values():
        group["rows"] = _merged_ranges(group["rows"], held)
    kept = [group for group in groups.values() if group["rows"]]
    if not kept:
        return None
    return {"schema_version": 2, "groups": sorted(kept, key=lambda group: group["rows"][0])}


def record_point_reviews(db: Session, points: Iterable[Measurement]) -> None:
    """Add the unit review each curated point holds to the channel row that stores the point.

    Points the call does not name keep the reviews they have, and a point no channel row
    stores is skipped.
    """
    reviewed: dict[tuple[UUID, UUID], dict[int, dict]] = defaultdict(dict)
    for point in points:
        row_index = (point.observation_origin or {}).get("row_index")
        review = (point.measurement_metadata or {}).get(REVIEW_KEY)
        if (
            point.ingestion_job_id is not None
            and point.acquisition_source_segment_id is not None
            and row_index is not None
            and review
        ):
            reviewed[(point.ingestion_job_id, point.acquisition_source_segment_id)][
                row_index
            ] = review
    if not reviewed:
        return
    channels = db.execute(
        select(
            MeasurementChannel.id,
            MeasurementChannel.ingestion_job_id,
            MeasurementChannel.acquisition_source_segment_id,
            MeasurementChannel.row_index,
            MeasurementChannel.unit_review,
        )
        .where(
            tuple_(
                MeasurementChannel.ingestion_job_id,
                MeasurementChannel.acquisition_source_segment_id,
            ).in_(sorted(reviewed))
        )
        .order_by(MeasurementChannel.id)
        .with_for_update()
    ).all()
    for channel_id, job_id, segment_id, row_index, stored in channels:
        held = sorted(row_index)
        covered = {
            row: review
            for row, review in reviewed[(job_id, segment_id)].items()
            if held[bisect_left(held, row):bisect_left(held, row) + 1] == [row]
        }
        if covered:
            db.execute(
                update(MeasurementChannel)
                .where(MeasurementChannel.id == channel_id)
                .values(unit_review=with_point_reviews(stored, covered, held))
            )
