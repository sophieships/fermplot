"""Derive run temporal boundaries from measurement timestamps."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as tz
from typing import Any, Sequence

from sqlalchemy.orm import Session

from app.models.domain import DataSource, Measurement, Run, UploadedFile

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunTemporalBoundaries:
    """Computed UTC boundaries for a run."""

    run_start_ts_utc: datetime | None
    run_end_ts_utc: datetime | None
    source: str | None = None


def _normalize_utc(value: datetime | None) -> datetime | None:
    """Normalize datetimes to timezone-aware UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=tz.utc)
    return value.astimezone(tz.utc)


def derive_boundaries_from_measurements(
    measurements: Sequence[Any],
    upload_anchor_utc: datetime | None,
    *,
    run_id: str | None = None,
) -> RunTemporalBoundaries:
    """Derive run boundaries using absolute timestamps first, then relative offsets.

    Fallback chain:
    1. Absolute measurement timestamps use min/max `ts_utc` directly.
    2. Relative-only rows use the upload anchor plus min/max `time_hours`.
    3. No measurements leaves boundaries unset and logs a warning.
    """
    absolute_timestamps = sorted(
        normalized
        for measurement in measurements
        if (normalized := _normalize_utc(getattr(measurement, "ts_utc", None))) is not None
    )
    if absolute_timestamps:
        return RunTemporalBoundaries(
            run_start_ts_utc=absolute_timestamps[0],
            run_end_ts_utc=absolute_timestamps[-1],
            source="absolute_timestamps",
        )

    relative_offsets = [
        float(offset)
        for measurement in measurements
        if (offset := getattr(measurement, "time_hours", None)) is not None
    ]
    if not relative_offsets:
        logger.warning(
            "Run %s has no measurements; leaving temporal boundaries unset",
            run_id or "<unknown>",
        )
        return RunTemporalBoundaries(None, None, source="no_measurements")

    normalized_anchor = _normalize_utc(upload_anchor_utc)
    if normalized_anchor is None:
        logger.warning(
            "Run %s has only relative measurements and no upload anchor; leaving "
            "temporal boundaries unset",
            run_id or "<unknown>",
        )
        return RunTemporalBoundaries(None, None, source="missing_upload_anchor")

    return RunTemporalBoundaries(
        run_start_ts_utc=normalized_anchor + timedelta(hours=min(relative_offsets)),
        run_end_ts_utc=normalized_anchor + timedelta(hours=max(relative_offsets)),
        source="relative_offsets",
    )


def get_run_upload_anchor(session: Session, run_id: str) -> datetime | None:
    """Return the earliest available upload anchor for a run."""
    candidates = (
        session.query(DataSource.ingested_at, UploadedFile.created_at)
        .outerjoin(UploadedFile, UploadedFile.id == DataSource.uploaded_file_id)
        .filter(DataSource.run_id == run_id)
        .all()
    )

    anchors = [
        normalized
        for ingested_at, uploaded_at in candidates
        if (
            normalized := _normalize_utc(ingested_at)
            or _normalize_utc(uploaded_at)
        )
        is not None
    ]
    return min(anchors) if anchors else None


def compute_run_temporal_boundaries(session: Session, run_id: str) -> RunTemporalBoundaries:
    """Compute run boundaries from persisted measurements and upload metadata."""
    measurements = (
        session.query(Measurement.ts_utc, Measurement.time_hours)
        .filter(Measurement.run_id == run_id)
        .all()
    )
    upload_anchor_utc = get_run_upload_anchor(session, run_id)
    return derive_boundaries_from_measurements(
        measurements,
        upload_anchor_utc,
        run_id=str(run_id),
    )


def update_run_temporal_boundaries(session: Session, run_id: str) -> RunTemporalBoundaries:
    """Update a run with derived temporal boundaries."""
    run = session.get(Run, run_id)
    if run is None:
        raise ValueError(f"Run {run_id} not found")

    boundaries = compute_run_temporal_boundaries(session, run_id)
    run.run_start_ts_utc = boundaries.run_start_ts_utc
    run.run_end_ts_utc = boundaries.run_end_ts_utc
    session.flush()
    return boundaries
