"""How an assay file's resolved sample metadata settles on the run's stored sample."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.kernel.refusals import CodedError
from app.models.domain import AssayResult, Sample, SampleImport
from app.services.assay_csv import ResolvedSampleMetadata
from app.services.run_frame_hours import ElapsedHoursDisagree, hours_on_origin

ASSAY_SAMPLE_FIELDS = (
    "sample_name",
    "sample_time_hours",
    "sample_ts_utc",
    "phase_label",
    "volume_ml",
)
SAMPLE_TIME_FIELDS = frozenset({"sample_time_hours", "sample_ts_utc"})
CORRECTABLE_SAMPLE_FIELDS = SAMPLE_TIME_FIELDS | {"volume_ml"}


class AssaySampleRefused(CodedError, ValueError):
    """An assay file's sample cannot be stored on the run as the file gives it."""


def corrected_assays(
    db: Session, run_id: str, data_source_id: str
) -> dict[tuple[UUID, UUID], AssayResult]:
    """Find corrected observations by their stable identity within this assay source."""
    return {
        (result.sample_id, result.measurement_type_id): result
        for result in db.query(AssayResult).filter(
            AssayResult.run_id == run_id,
            AssayResult.data_source_id == data_source_id,
            AssayResult.correction_history != [],
        )
    }


def assay_sample_hours(
    row_number: int,
    sample: Sample | ResolvedSampleMetadata,
    origin: datetime | None,
    *,
    origin_declared: bool,
) -> float | None:
    """Return the hours the sample stores on the run origin.

    Raises:
        AssaySampleRefused: ``time_inconsistent``, naming the sample's row and both
            values, when its hours are not the hours of its timestamp on a declared origin.
    """
    hours, timestamp = sample.sample_time_hours, sample.sample_ts_utc
    if timestamp is None:
        return hours
    try:
        return hours_on_origin(
            "sample_time_hours", timestamp, origin, hours, check_supplied=origin_declared
        )
    except ElapsedHoursDisagree as exc:
        shown = timestamp.isoformat()
        raise AssaySampleRefused(
            f"Row {row_number}: sample_timestamp {shown!r} is "
            f"{exc.derived_hours:.6f} h after the run origin but sample_time_hours "
            f"says {exc.supplied_hours:.6f} h",
            code="time_inconsistent",
            context={
                "row": row_number,
                "column": "sample_time_hours",
                "value": exc.supplied_hours,
                "sample_code": sample.sample_code,
                "sample_timestamp": shown,
                "timestamp_hours": round(exc.derived_hours, 6),
            },
        ) from exc


def reconcile_assay_sample(
    db: Session,
    sample: Sample,
    metadata: ResolvedSampleMetadata,
    row_number: int,
    data_source_id: str,
    origin: datetime | None,
    *,
    origin_declared: bool,
) -> None:
    """Fill the stored sample's absent metadata from the file's resolved metadata.

    A sample whose hours or timestamp the file fills is placed on the run origin again.

    Raises:
        AssaySampleRefused: ``assay_sample_metadata_conflict`` when the file gives the
            sample a different value, or ``time_inconsistent`` when the hours and
            timestamp it fills disagree on a declared origin.
    """
    corrected = CORRECTABLE_SAMPLE_FIELDS.intersection(
        field for correction in sample.correction_history for field in correction["after"]
    )
    times_before = (sample.sample_time_hours, sample.sample_ts_utc)
    for field in ASSAY_SAMPLE_FIELDS:
        incoming = getattr(metadata, field)
        existing = getattr(sample, field)
        if incoming is None or field in corrected:
            continue
        # A supported run rebase changes elapsed hours, not the physical instant;
        # replaying retained source hours must not undo that rebase (#644).
        if (
            field == "sample_time_hours"
            and existing is not None
            and metadata.sample_ts_utc is not None
            and sample.sample_ts_utc == metadata.sample_ts_utc
        ):
            continue
        if existing is not None and existing != incoming:
            sources = [
                str(value)
                for (value,) in db.query(SampleImport.data_source_id)
                .filter(SampleImport.sample_id == sample.id)
                .distinct()
                .all()
            ]
            if sample.data_source_id is not None:
                sources.append(str(sample.data_source_id))
            raise AssaySampleRefused(
                f"Row {row_number}: sample {sample.sample_code!r} has conflicting "
                f"{field} from source {data_source_id}; existing sources: "
                f"{', '.join(sorted(set(sources))) or 'manual'}",
                code="assay_sample_metadata_conflict",
                context={
                    "row": row_number,
                    "sample_code": sample.sample_code,
                    "field": field,
                    "data_source_id": str(data_source_id),
                    "existing_source_ids": sorted(set(sources)),
                },
            )
        if existing is None:
            setattr(sample, field, incoming)
    if not SAMPLE_TIME_FIELDS & corrected:
        if sample.sample_ts_raw is None:
            sample.sample_ts_raw = metadata.sample_ts_raw
        if sample.timezone is None:
            sample.timezone = metadata.timestamp_timezone
    if (sample.sample_time_hours, sample.sample_ts_utc) != times_before:
        sample.sample_time_hours = assay_sample_hours(
            row_number, sample, origin, origin_declared=origin_declared
        )
