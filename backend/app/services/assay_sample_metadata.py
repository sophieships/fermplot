"""Validate and coalesce the facts reported on repeated rows of an assay sample."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.core.assay_rows import AssayCSVError, ParsedAssayRow
from app.core.withdrawal_kinds import WithdrawalKind


@dataclass(frozen=True)
class ResolvedSampleMetadata:
    """Validated sample-scoped metadata coalesced across assay result rows."""

    sample_code: str
    sample_name: str | None
    sample_time_hours: float | None
    sample_ts_utc: datetime | None
    sample_ts_raw: str | None
    timestamp_timezone: str | None
    source_offset: str | None
    phase_label: str | None
    volume_ml: float | None = None
    withdrawal_kind: WithdrawalKind | None = None
    storage_condition: dict[str, float | str] | None = None


def validate_sample_metadata(rows: Sequence[ParsedAssayRow]) -> None:
    """Reject conflicting sample-scoped values repeated for one sample code."""
    seen: dict[str, dict[str, tuple[object, object, int]]] = {}
    for row in rows:
        sample_values = (
            ("sample_name", row.sample_name, row.sample_name),
            ("sample_time_hours", row.sample_time_hours, row.sample_time_hours),
            ("sample_timestamp", row.sample_ts_utc, row.sample_ts_raw),
            ("phase_label", row.phase_label, row.phase_label),
            ("sample_volume_ml", row.volume_ml, row.volume_ml),
            ("withdrawal_kind", row.withdrawal_kind, row.withdrawal_kind),
            ("sample_storage", row.storage_condition, row.storage_condition),
        )
        values_by_field = seen.setdefault(row.sample_code, {})
        for field, semantic_value, display_value in sample_values:
            if semantic_value is None:
                continue
            previous = values_by_field.get(field)
            if previous is None:
                values_by_field[field] = (semantic_value, display_value, row.row_number)
                continue
            previous_value, previous_display, previous_row_number = previous
            if semantic_value != previous_value:
                raise AssayCSVError(
                    f"Sample {row.sample_code!r} has conflicting {field} values "
                    f"{previous_display!r} (row {previous_row_number}) and "
                    f"{display_value!r} (row {row.row_number})"
                )


def resolve_sample_metadata(
    rows: Sequence[ParsedAssayRow],
) -> dict[str, ResolvedSampleMetadata]:
    """Coalesce validated sample metadata without changing source rows."""
    validate_sample_metadata(rows)
    resolved: dict[str, ResolvedSampleMetadata] = {}
    for row in rows:
        current = resolved.get(row.sample_code)
        if current is None:
            resolved[row.sample_code] = ResolvedSampleMetadata(
                sample_code=row.sample_code,
                sample_name=row.sample_name,
                sample_time_hours=row.sample_time_hours,
                sample_ts_utc=row.sample_ts_utc,
                sample_ts_raw=row.sample_ts_raw,
                timestamp_timezone=row.timestamp_timezone,
                source_offset=row.source_offset,
                phase_label=row.phase_label,
                volume_ml=row.volume_ml,
                withdrawal_kind=row.withdrawal_kind,
                storage_condition=row.storage_condition,
            )
            continue

        sample_ts_utc = current.sample_ts_utc
        sample_ts_raw = current.sample_ts_raw
        if sample_ts_utc is None and row.sample_ts_utc is not None:
            sample_ts_utc = row.sample_ts_utc
            sample_ts_raw = row.sample_ts_raw

        timestamp_timezone = current.timestamp_timezone
        if timestamp_timezone is None and row.timestamp_timezone is not None:
            timestamp_timezone = row.timestamp_timezone
        source_offset = current.source_offset
        if source_offset is None and row.source_offset is not None:
            source_offset = row.source_offset

        resolved[row.sample_code] = ResolvedSampleMetadata(
            sample_code=row.sample_code,
            sample_name=(
                current.sample_name if current.sample_name is not None else row.sample_name
            ),
            sample_time_hours=(
                current.sample_time_hours
                if current.sample_time_hours is not None
                else row.sample_time_hours
            ),
            sample_ts_utc=sample_ts_utc,
            sample_ts_raw=sample_ts_raw,
            timestamp_timezone=timestamp_timezone,
            source_offset=source_offset,
            phase_label=(
                current.phase_label if current.phase_label is not None else row.phase_label
            ),
            volume_ml=current.volume_ml if current.volume_ml is not None else row.volume_ml,
            withdrawal_kind=current.withdrawal_kind or row.withdrawal_kind,
            storage_condition=current.storage_condition or row.storage_condition,
        )
    return resolved
