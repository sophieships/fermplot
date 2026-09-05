"""Stable identities for curated measurement corrections."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypeAlias

from sqlalchemy.orm import Session

from app.models.domain import Measurement, MeasurementNormalized, MeasurementRaw
from app.services.audit_snapshots import JsonValue

TargetIdentity: TypeAlias = dict[str, JsonValue]


def measurement_target_identities(
    db: Session,
    measurements: Sequence[Measurement],
) -> list[TargetIdentity]:
    """Return ordered raw-lineage identities with metric/time fallbacks."""
    normalized_ids = {
        measurement.normalized_measurement_id
        for measurement in measurements
        if measurement.normalized_measurement_id is not None
    }
    lineage_by_normalized_id = {}
    if normalized_ids:
        rows = (
            db.query(
                MeasurementNormalized.id,
                MeasurementRaw.data_source_id,
                MeasurementRaw.row_index,
                MeasurementRaw.column_name,
            )
            .join(
                MeasurementRaw,
                MeasurementNormalized.raw_measurement_id == MeasurementRaw.id,
            )
            .filter(MeasurementNormalized.id.in_(normalized_ids))
            .all()
        )
        lineage_by_normalized_id = {row.id: row for row in rows}

    identities = []
    for measurement in measurements:
        secondary: TargetIdentity = {
            "measurement_type_id": str(measurement.measurement_type_id),
        }
        if measurement.acquisition_id is not None:
            secondary["acquisition_id"] = str(measurement.acquisition_id)
        if measurement.ts_utc is not None:
            secondary["ts_utc"] = measurement.ts_utc.isoformat()
        else:
            secondary["time_hours"] = measurement.time_hours

        identity: TargetIdentity = {
            "kind": "measurement",
            "secondary": secondary,
        }
        lineage = lineage_by_normalized_id.get(measurement.normalized_measurement_id)
        if lineage is not None:
            identity["primary"] = {
                "data_source_id": str(lineage.data_source_id),
                "row_index": lineage.row_index,
                "column_name": lineage.column_name,
            }
        identities.append(identity)
    return identities


def column_target_identity(
    *,
    data_source_id: object,
    column_name: str,
) -> list[TargetIdentity]:
    """Return the stable source-column identity for a metric remap."""
    return [
        {
            "kind": "column",
            "data_source_id": str(data_source_id),
            "column_name": column_name,
        }
    ]
