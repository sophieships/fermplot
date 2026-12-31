"""How an assay file's resolved sample metadata settles on the run's stored sample."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.assay_rows import ParsedAssayRow
from app.kernel.refusals import CodedError
from app.models.domain import Sample, SampleImport
from app.services.assay_sample_metadata import ResolvedSampleMetadata
from app.services.run_frame_hours import ElapsedHoursDisagree, hours_on_origin
from app.services.sample_writes import create_sample, withdrawal_kind_origin

_ASSAY_SAMPLE_FIELDS = (
    "sample_name",
    "sample_time_hours",
    "sample_ts_utc",
    "phase_label",
    "volume_ml",
    "withdrawal_kind",
    "storage_condition",
)
SAMPLE_TIME_FIELDS = frozenset({"sample_time_hours", "sample_ts_utc"})
CORRECTABLE_SAMPLE_FIELDS = SAMPLE_TIME_FIELDS | {
    "volume_ml",
    "withdrawal_kind",
    "storage_condition",
}


class AssaySampleRefused(CodedError, ValueError):
    """An assay file's sample cannot be stored on the run as the file gives it."""


def sample_metadata_snapshot(sample: Sample) -> dict[str, object]:
    """Keep the sample fields an assay import can fill for the audit."""
    fields = (*_ASSAY_SAMPLE_FIELDS, "kind_origin", "sample_ts_raw", "timezone")
    return {field: getattr(sample, field) for field in fields}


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


def create_imported_sample(
    db: Session,
    run_id: UUID | str,
    metadata: ResolvedSampleMetadata,
    row_number: int,
    origin: datetime | None,
    *,
    origin_declared: bool,
    actor: str,
) -> Sample:
    """Store the shared sample facts of an imported assay on the locked run."""
    return create_sample(
        db,
        actor=actor,
        run_id=run_id,
        run_origin=origin,
        sample_code=metadata.sample_code,
        sample_name=metadata.sample_name,
        sample_time_hours=assay_sample_hours(
            row_number, metadata, origin, origin_declared=origin_declared
        ),
        sample_ts_utc=metadata.sample_ts_utc,
        sample_ts_raw=metadata.sample_ts_raw,
        timezone=metadata.timestamp_timezone,
        time_source="export",
        source_type="csv_upload",
        phase_label=metadata.phase_label,
        volume_ml=metadata.volume_ml,
        withdrawal_kind=metadata.withdrawal_kind,
        storage_condition=metadata.storage_condition,
    )


def reconcile_assay_sample(
    db: Session,
    sample: Sample,
    metadata: ResolvedSampleMetadata,
    row_number: int,
    data_source_id: str,
    origin: datetime | None,
    *,
    origin_declared: bool,
    actor: str = "system",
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
    kind = metadata.withdrawal_kind
    if (
        kind is not None
        and "withdrawal_kind" not in corrected
        and sample.kind_origin["kind"] == "default_rule"
    ):
        sample.withdrawal_kind = kind
        sample.kind_origin = withdrawal_kind_origin(kind, actor)
    times_before = (sample.sample_time_hours, sample.sample_ts_utc)
    for field in _ASSAY_SAMPLE_FIELDS:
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


def group_endpoint_readings(rows: Sequence[ParsedAssayRow]) -> dict[str, list[dict[str, Any]]]:
    """Keep untimed cells on their source even if another file later dates the sample."""
    endpoints: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row.is_endpoint:
            endpoints.setdefault(row.sample_code, []).append(
                {
                    "row_number": row.row_number,
                    "field": row.source_field,
                    "name": row.analyte,
                    "value": row.value,
                    "unit": row.unit or None,
                    "quality": row.quality,
                }
            )
    return endpoints


def stage_sample_import(
    db: Session,
    sample: Sample,
    job_id: UUID,
    data_source_id: str,
    reported: dict[str, Any],
    endpoints: list[dict[str, Any]] | None,
) -> None:
    """Persist the association without transferring ownership of the physical sample."""
    db.add(
        SampleImport(
            reported=reported,
            endpoint_readings=endpoints,
            sample_id=sample.id,
            data_source_id=data_source_id,
            ingestion_job_id=job_id,
        )
    )
    db.flush()


def reported_sample_fields(
    db: Session, sample: Sample | None, metadata: ResolvedSampleMetadata
) -> dict[str, Any]:
    """Keep source facts before reconciliation derives hours or fills another sample."""
    facts = asdict(metadata)
    if metadata.sample_ts_utc is not None:
        facts["sample_ts_utc"] = metadata.sample_ts_utc.isoformat()
    if sample is not None and sample.source_type != "csv_upload":
        prior = db.scalar(select(SampleImport.reported).where(SampleImport.sample_id == sample.id))
        facts["manual"] = (
            prior["manual"]
            if prior is not None and "manual" in prior
            else [
                key
                for key, value in sample_metadata_snapshot(sample).items()
                if value is not None
                and not (key == "withdrawal_kind" and sample.kind_origin["kind"] == "default_rule")
            ]
        )
    return facts
