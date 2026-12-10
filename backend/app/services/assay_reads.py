"""Shared projections of stored samples and assay results into their read schemas."""

from array import array
from typing import Any, cast

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import ColumnElement, and_, false, func, or_
from sqlalchemy.engine import Row
from sqlalchemy.orm import Query, Session, aliased

from app.core.quality import validate_quality_value
from app.models.domain import Acquisition, AssayResult, MeasurementType, Sample, Unit
from app.schemas.samples import AssayResultRead, CanonicalStatus, SampleRead
from app.services.scientific_eligibility import EVIDENCE_KEY, REVIEW_KEY


class AssayReadings:
    """Accumulate placed assay values in double-precision columns."""

    def __init__(self) -> None:
        self.hours = array("d")
        self.values = array("d")

    def append(self, hours: float, value: float | None) -> None:
        """Record one sample, using NaN for an unavailable reading."""
        self.hours.append(hours)
        self.values.append(float("nan") if value is None else value)

    def columns(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """View the accumulated columns after the last observation is added."""
        return np.frombuffer(self.hours, dtype=np.float64), np.frombuffer(
            self.values, dtype=np.float64
        )


def assay_projection() -> ColumnElement[bool]:
    """Identify assay aliases for observations already represented as measurements."""
    return func.coalesce(
        or_(
            AssayResult.measurement_id.isnot(None),
            and_(
                Acquisition.source_kind == "timeseries",
                AssayResult.observation_origin["kind"].astext == "source_cell",
            ),
        ),
        false(),
    )


def assay_result_query(
    db: Session,
) -> Query[Row[AssayResult, MeasurementType, Unit | None, Unit | None]]:
    """Read assay results with their metric, reported unit, and canonical unit."""
    CanonicalUnit = aliased(Unit)
    query = (
        db.query(AssayResult, MeasurementType, Unit, CanonicalUnit)
        .join(MeasurementType, AssayResult.measurement_type_id == MeasurementType.id)
        .outerjoin(Unit, AssayResult.unit_id == Unit.id)
        .outerjoin(CanonicalUnit, AssayResult.canonical_unit_id == CanonicalUnit.id)
    )
    return cast(Query[Row[AssayResult, MeasurementType, Unit | None, Unit | None]], query)


def sample_read(sample: Sample) -> SampleRead:
    """Project one stored sample, keeping its recorded time source and raw instant."""
    return SampleRead(
        id=sample.id,
        run_id=sample.run_id,
        data_source_id=sample.data_source_id,
        sample_code=sample.sample_code,
        sample_name=sample.sample_name,
        sample_time_hours=sample.sample_time_hours,
        sample_ts_utc=sample.sample_ts_utc,
        sample_ts_raw=sample.sample_ts_raw,
        timezone=sample.timezone,
        time_source=sample.time_source,
        source_type=sample.source_type,
        run_event_id=sample.run_event_id,
        phase_label=sample.phase_label,
        volume_ml=sample.volume_ml,
        withdrawal_kind=sample.withdrawal_kind,
        storage_condition=sample.storage_condition,
        kind_origin=sample.kind_origin,
        metadata=sample.sample_metadata,
        created_at=sample.created_at,
        updated_at=sample.updated_at,
    )


def canonical_status(result: AssayResult, metric: MeasurementType) -> CanonicalStatus:
    """Say why a result does or does not carry a canonical value.

    An analyte with no ``default_unit_id`` defines no canonical unit and a result with no
    numeric value has nothing to convert, so nothing was expected of either row; the
    reader must not read those as a failed conversion.
    """
    if result.value_numeric is None:
        return "no_value"
    if result.canonical_value_numeric is not None:
        return "converted"
    return "canonical_unit_missing" if metric.default_unit_id is None else "unconvertible"


def assay_result_read(
    result: AssayResult,
    metric: MeasurementType,
    unit: Unit | None,
    canonical_unit: Unit | None,
) -> AssayResultRead:
    """Project one assay result beside its reported and canonical unit symbols."""
    return AssayResultRead(
        id=result.id,
        sample_id=result.sample_id,
        run_id=result.run_id,
        data_source_id=result.data_source_id,
        measurement_type_id=result.measurement_type_id,
        metric_code=metric.code,
        metric_display_name=metric.name,
        measurement_type_version=result.measurement_type_version,
        unit_id=result.unit_id,
        unit_symbol=unit.symbol if unit is not None else None,
        canonical_unit_id=result.canonical_unit_id,
        canonical_unit_symbol=canonical_unit.symbol if canonical_unit is not None else None,
        canonical_status=canonical_status(result, metric),
        measurement_id=result.measurement_id,
        acquisition_id=result.acquisition_id,
        acquisition_source_segment_id=result.acquisition_source_segment_id,
        observation_origin=result.observation_origin,
        value_numeric=result.value_numeric,
        censoring=result.censoring,
        canonical_value_numeric=result.canonical_value_numeric,
        value_text=result.value_text,
        value_json=result.value_json,
        method=result.method,
        aliquot=result.aliquot,
        injection=result.injection,
        repeat_ordinal=result.repeat_ordinal,
        preparation=result.preparation,
        dilution_factor=result.dilution_factor,
        quality=validate_quality_value(result.quality),
        validation_flags=result.validation_flags,
        metadata=result.result_metadata,
        created_at=result.created_at,
        updated_at=result.updated_at,
    )


def assay_value_snapshot(result: AssayResult) -> dict[str, Any]:
    """Capture the reported and canonical assay value with its unit evidence."""
    metadata = result.result_metadata or {}
    return {
        "value_numeric": result.value_numeric,
        "value_text": result.value_text,
        "value_json": result.value_json,
        "censoring": result.censoring,
        "unit_id": str(result.unit_id) if result.unit_id else None,
        "canonical_value_numeric": result.canonical_value_numeric,
        "canonical_unit_id": str(result.canonical_unit_id) if result.canonical_unit_id else None,
        **{key: metadata[key] for key in (EVIDENCE_KEY, REVIEW_KEY) if key in metadata},
    }
