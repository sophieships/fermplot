"""Channel rows of an ingestion generation, built from in-memory curated points."""

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.quality import ValidationFlag, validate_quality_value, validate_validation_flags
from app.db.bulk import insert_models_in_batches
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CHANNEL_VALUE_CONDITION_CODES,
    MeasurementChannel,
    ValueCondition,
)

CHUNK_POINTS = 100_000

_FINITE = CHANNEL_VALUE_CONDITION_CODES.index(ValueCondition.FINITE)


@dataclass(frozen=True, slots=True)
class ChannelPoint:
    """One curated observation ready to pack into a ``measurement_channels`` row."""

    workspace_id: UUID
    run_id: UUID
    data_source_id: UUID
    acquisition_id: UUID
    acquisition_source_segment_id: UUID
    row_index: int
    column_name: str
    measurement_type_id: UUID | None
    measurement_type_version: int | None
    variable_name: str | None
    variable_display_name: str | None
    unit_symbol: str | None
    unit_id: UUID | None
    source_unit_id: UUID | None
    unit_resolution: str
    unit_evidence: Mapping[str, Any] | None
    metric_mapping_id: UUID | None
    time_hours: float
    ts_utc: datetime | None
    time_source: str | None
    timezone: str | None
    value_numeric: float | None
    original_value: float | None
    value_condition: str
    quality: str
    validation_flags: list[ValidationFlag] | None = None
    unit_review: Mapping[str, Any] | None = None


def _channel_constants(point: ChannelPoint, zone: str | None) -> dict[str, object]:
    return {
        "workspace_id": str(point.workspace_id),
        "run_id": str(point.run_id),
        "data_source_id": str(point.data_source_id),
        "acquisition_id": str(point.acquisition_id),
        "column_name": point.column_name,
        "measurement_type_id": point.measurement_type_id,
        "measurement_type_version": point.measurement_type_version,
        "variable_name": point.variable_name,
        "variable_display_name": point.variable_display_name,
        "unit_symbol": point.unit_symbol,
        "unit_id": point.unit_id,
        "source_unit_id": point.source_unit_id,
        "unit_resolution": point.unit_resolution,
        "unit_evidence": point.unit_evidence,
        "metric_mapping_id": point.metric_mapping_id,
        "time_source": point.time_source,
        "timezone": point.timezone or zone,
    }


def _chunks(points: list[ChannelPoint]) -> Iterator[list[ChannelPoint]]:
    start = 0
    while start < len(points):
        end = min(start + CHUNK_POINTS, len(points))
        while end < len(points) and points[end].row_index == points[end - 1].row_index:
            end += 1
        yield points[start:end]
        start = end


def _validated_point_value(point: ChannelPoint) -> tuple[float, int]:
    """Check value/condition pairing and return the stored float and condition code."""
    condition = ValueCondition(point.value_condition)
    code = CHANNEL_VALUE_CONDITION_CODES.index(condition)
    value = point.value_numeric
    if condition is ValueCondition.FINITE:
        if value is None or not math.isfinite(value):
            raise ValueError(
                f"Finite point at row {point.row_index} of {point.column_name!r} "
                f"requires a finite numeric value (got {value!r})"
            )
        return float(value), code
    if value is not None and not math.isnan(value):
        raise ValueError(
            f"Non-finite point ({condition.value}) at row {point.row_index} of "
            f"{point.column_name!r} cannot carry a numeric value (got {value!r})"
        )
    return float("nan"), code


def _channel_row(
    job_id: UUID,
    segment_id: UUID,
    chunk_no: int,
    constants: dict[str, object],
    points: list[ChannelPoint],
) -> MeasurementChannel:
    times = [point.time_hours for point in points]
    paired = [_validated_point_value(point) for point in points]
    values = [value for value, _ in paired]
    conditions = [code for _, code in paired]
    rows = [point.row_index for point in points]
    qualities = [
        CHANNEL_QUALITY_CODES.index(validate_quality_value(point.quality)) for point in points
    ]
    stamps = [point.ts_utc for point in points]
    flags: dict[str, list[ValidationFlag]] = {}
    for row, point in zip(rows, points, strict=True):
        validated_flags = validate_validation_flags(point.validation_flags)
        if validated_flags is not None and len(validated_flags) > 0:
            flags[str(row)] = validated_flags
    reviews = {
        row: point.unit_review
        for row, point in zip(rows, points, strict=True)
        if point.unit_review is not None and len(point.unit_review) > 0
    }
    finite = [
        (time, row, value)
        for time, row, value, condition in zip(times, rows, values, conditions, strict=True)
        if condition == _FINITE and not math.isnan(value)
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
        source_value=[point.original_value for point in points] if converted else None,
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
    points: Sequence[ChannelPoint],
    *,
    instants_validated: bool = False,
) -> int:
    """Insert one channel row per segment and chunk of a generation's curated points.

    A chunk holds ``CHUNK_POINTS`` points, extended so a source row never straddles two
    chunks. A channel whose source unit differs from its canonical unit also holds the
    reported value each point kept from before normalization. The channel's ``timezone``
    is the zone its naive timestamps were placed in; a point whose timestamp carried its
    own offset names no zone and takes the channel's.

    Returns:
        The number of channel rows written.

    Raises:
        ValueError: When a value the channel row holds once varies among its points, a
            finite/condition pairing is broken, a source row repeats within one segment,
            or two non-projected points share a physical instant for the same metric in
            one acquisition.
    """
    segments: dict[UUID, list[ChannelPoint]] = defaultdict(list)
    seen_instants: set[tuple[UUID, UUID, datetime]] = set()
    for point in points:
        if point.row_index < 0:
            raise ValueError(
                f"Point of {point.column_name!r} in job {job_id} has negative row_index "
                f"{point.row_index}"
            )
        if not math.isfinite(point.time_hours):
            raise ValueError(
                f"Point at row {point.row_index} of {point.column_name!r} in job {job_id} "
                f"has non-finite time_hours {point.time_hours!r}"
            )
        if (
            not instants_validated
            and point.ts_utc is not None
            and point.time_source != "projected"
            and point.measurement_type_id is not None
        ):
            instant_key = (point.acquisition_id, point.measurement_type_id, point.ts_utc)
            if instant_key in seen_instants:
                raise ValueError(
                    f"Duplicate physical instant {point.ts_utc.isoformat()} for metric "
                    f"{point.measurement_type_id} in acquisition {point.acquisition_id}"
                )
            seen_instants.add(instant_key)
        segments[point.acquisition_source_segment_id].append(point)
    channels = []
    for segment_id, segment_points in segments.items():
        segment_points.sort(key=lambda point: point.row_index)
        for previous, current in zip(segment_points, segment_points[1:], strict=False):
            if previous.row_index == current.row_index:
                raise ValueError(
                    f"Duplicate row_index {current.row_index} in segment {segment_id} "
                    f"of job {job_id}"
                )
        zone = next(
            (point.timezone for point in segment_points if point.timezone not in (None, "")),
            None,
        )
        constants = _channel_constants(segment_points[0], zone)
        for point in segment_points[1:]:
            varying = [
                f"{key} ({constants[key]!r} and {value!r})"
                for key, value in sorted(_channel_constants(point, zone).items())
                if value != constants[key]
            ]
            if varying:
                raise ValueError(
                    f"Channel {constants['column_name']!r} of job {job_id} varies in "
                    f"{', '.join(varying)} at row {point.row_index}"
                )
        channels.extend(
            _channel_row(job_id, segment_id, chunk_no, constants, chunk)
            for chunk_no, chunk in enumerate(_chunks(segment_points))
        )
    insert_models_in_batches(db, channels)
    return len(channels)


_POINT_ONLY = ("schema_version", "normalized_id", "manifest_digest")
_GROUP_ONLY = ("manifest_digests", "rows")


def _content_key(
    document: Mapping[str, object], left_out: tuple[str, ...]
) -> tuple[tuple[str, object], ...]:
    return tuple(sorted((key, value) for key, value in document.items() if key not in left_out))


def _without_rows(ranges: list[list[int]], rows: list[int]) -> list[list[int]]:
    kept = []
    for first, last in ranges:
        start = first
        for row in rows[bisect_left(rows, first) : bisect_right(rows, last)]:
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
    stored: Mapping[str, Any] | None,
    reviews: Mapping[int, Mapping[str, Any]],
    held: Sequence[int],
) -> dict[str, object] | None:
    """Return a channel's ``unit_review`` once the points in ``reviews`` hold their documents.

    ``reviews`` maps a row index to the review document its point holds, and ``held`` is
    the channel's row indices in ascending order. Points that share every field but
    ``normalized_id`` and ``manifest_digest`` form one group, which keeps their
    row-index ranges and each digest once, in the order first seen. A range starts and
    ends on a row the channel holds and spans the rows it lacks, so two ranges of a group
    stay apart only where a point between them is in another state. A point leaves the
    group an earlier review put it in, and a group left without points is dropped. Groups
    are ordered by their first row index.
    """
    named = sorted(reviews)
    groups: dict[tuple[tuple[str, object], ...], dict[str, Any]] = {}
    for group in (stored or {}).get("groups", []):
        rows = _without_rows(group["rows"], named)
        if rows:
            groups[_content_key(group, _GROUP_ONLY)] = {
                **group,
                "manifest_digests": list(group["manifest_digests"]),
                "rows": rows,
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
