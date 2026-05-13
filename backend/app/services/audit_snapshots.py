"""Typed JSON snapshots used by curation and audit records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeAlias, TypedDict, cast

from sqlalchemy.sql.elements import Null

from app.models.domain import Measurement, MeasurementType, MetricMapping, Unit

JsonValue: TypeAlias = (
    str | int | float | bool | None | Mapping[str, "JsonValue"] | Sequence["JsonValue"]
)


class MeasurementSnapshot(TypedDict):
    """Serialized curated measurement state for curation before/after payloads."""

    id: str
    quality: str
    value_numeric: float | None
    value_text: str | None
    value_json: JsonValue | None
    measurement_metadata: Mapping[str, JsonValue] | None
    measurement_type_id: str | None
    measurement_type_version: int | None


class MappingSnapshot(TypedDict):
    """Serialized metric mapping state for curation and mapping audit payloads."""

    id: str
    data_source_id: str
    column_name: str
    measurement_type_id: str
    measurement_type_code: str | None
    unit_id: str | None
    unit_symbol: str | None
    resolution_method: str
    confidence: float | None
    candidates: Sequence[JsonValue]
    is_confirmed: bool


class MeasurementListState(TypedDict):
    """Before/after payload for measurement-only curation actions."""

    measurements: list[MeasurementSnapshot]


class MappingCounts(TypedDict):
    """Counts of rows affected by a metric remap."""

    raw_rows: int
    curated_rows: int


class RequestedMapping(TypedDict):
    """User-requested target mapping values for remap_metric."""

    measurement_type_code: str
    measurement_type_id: str
    unit_id: str | None
    unit_symbol: str | None
    clear_unit: bool
    confirm_mapping: bool


class JobSnapshot(TypedDict):
    """Serialized ingestion job state embedded in curation action payloads."""

    id: str
    data_source_id: str
    status: str
    current_step: str | None
    error_message: str | None


class ErrorSnapshot(TypedDict):
    """Serialized exception details for failed remap/reversal actions."""

    type: str
    message: str


class RemapBeforeState(TypedDict):
    """Before-state payload for remap actions."""

    mapping: MappingSnapshot
    affected_counts: MappingCounts


class RemapAppliedAfterState(TypedDict):
    """After-state payload for successful remap actions."""

    mapping: MappingSnapshot
    requested_mapping: RequestedMapping
    affected_counts: MappingCounts
    reprocess_job: JobSnapshot


class RemapFailedAfterState(TypedDict):
    """After-state payload for failed remap actions."""

    mapping: MappingSnapshot
    requested_mapping: RequestedMapping
    reprocess_job: JobSnapshot
    error: ErrorSnapshot


class ReverseRemapBeforeState(TypedDict):
    """Before-state payload for remap reversal actions."""

    mapping: MappingSnapshot


class ReverseRemapAppliedAfterState(TypedDict):
    """After-state payload for successful remap reversals."""

    mapping: MappingSnapshot
    affected_counts: MappingCounts
    reprocess_job: JobSnapshot


class ReverseRemapFailedAfterState(TypedDict):
    """After-state payload for failed remap reversals."""

    mapping: MappingSnapshot
    target_mapping: MappingSnapshot
    reprocess_job: JobSnapshot
    error: ErrorSnapshot


CurationBeforeState: TypeAlias = (
    MeasurementListState | RemapBeforeState | ReverseRemapBeforeState
)
CurationAfterState: TypeAlias = (
    MeasurementListState
    | RemapAppliedAfterState
    | RemapFailedAfterState
    | ReverseRemapAppliedAfterState
    | ReverseRemapFailedAfterState
)


def measurement_snapshot(measurement: Measurement) -> MeasurementSnapshot:
    """Build the canonical curated measurement audit snapshot."""
    value_json = measurement.value_json
    return {
        "id": str(measurement.id),
        "quality": measurement.quality,
        "value_numeric": measurement.value_numeric,
        "value_text": measurement.value_text,
        "value_json": None if isinstance(value_json, Null) else cast(JsonValue, value_json),
        "measurement_metadata": cast(
            Mapping[str, JsonValue] | None,
            measurement.measurement_metadata,
        ),
        "measurement_type_id": (
            str(measurement.measurement_type_id)
            if measurement.measurement_type_id is not None
            else None
        ),
        "measurement_type_version": measurement.measurement_type_version,
    }


def mapping_snapshot(
    mapping: MetricMapping,
    *,
    metric: MeasurementType | None = None,
    unit: Unit | None = None,
) -> MappingSnapshot:
    """Build the canonical metric mapping audit snapshot."""
    return {
        "id": str(mapping.id),
        "data_source_id": str(mapping.data_source_id),
        "column_name": mapping.column_name,
        "measurement_type_id": str(mapping.measurement_type_id),
        "measurement_type_code": metric.code if metric is not None else None,
        "unit_id": str(mapping.unit_id) if mapping.unit_id else None,
        "unit_symbol": unit.symbol if unit is not None else None,
        "resolution_method": mapping.resolution_method,
        "confidence": mapping.confidence,
        "candidates": cast(Sequence[JsonValue], mapping.candidates_json or []),
        "is_confirmed": mapping.is_confirmed,
    }
