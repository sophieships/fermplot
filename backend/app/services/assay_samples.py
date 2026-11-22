"""How an assay file's resolved sample metadata settles on the run's stored sample."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.kernel.refusals import CodedError
from app.models.domain import Sample, SampleImport
from app.services.assay_csv import ResolvedSampleMetadata
from app.services.run_frame_hours import (
    ElapsedHoursDisagree,
    elapsed_hours_on_origin,
    hours_on_origin,
)

ASSAY_SAMPLE_FIELDS = ("sample_name", "sample_time_hours", "sample_ts_utc", "phase_label")


class AssaySampleRefused(CodedError, ValueError):
    """An assay file's sample cannot be stored on the run as the file gives it."""


def refuse_inconsistent_sample_time(
    row_number: int, sample: Sample | ResolvedSampleMetadata, origin: datetime | None
) -> None:
    """Refuse sample hours that are not the hours of the sample's timestamp on the run origin.

    Raises:
        AssaySampleRefused: ``time_inconsistent``, naming the sample's row and both values.
    """
    hours, timestamp = sample.sample_time_hours, sample.sample_ts_utc
    if origin is None or hours is None or timestamp is None:
        return
    try:
        hours_on_origin("sample_time_hours", timestamp, origin, hours)
    except ElapsedHoursDisagree as exc:
        shown = sample.sample_ts_raw or timestamp.isoformat()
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
) -> None:
    """Fill the stored sample's absent metadata from the file's resolved metadata.

    Raises:
        AssaySampleRefused: ``assay_sample_metadata_conflict`` when the file gives the
            sample a different value, or ``time_inconsistent`` when the hours and
            timestamp it fills disagree on the run origin.
    """
    times_before = (sample.sample_time_hours, sample.sample_ts_utc)
    for field in ASSAY_SAMPLE_FIELDS:
        incoming = getattr(metadata, field)
        existing = getattr(sample, field)
        if incoming is None:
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
    if sample.sample_ts_raw is None:
        sample.sample_ts_raw = metadata.sample_ts_raw
    if sample.timezone is None:
        sample.timezone = metadata.timestamp_timezone
    if (sample.sample_time_hours, sample.sample_ts_utc) != times_before:
        refuse_inconsistent_sample_time(row_number, sample, origin)
    sample.sample_time_hours = elapsed_hours_on_origin(
        db,
        sample.run_id,
        "sample_time_hours",
        sample.sample_ts_utc,
        sample.sample_time_hours,
        keep_supplied=True,
    )
