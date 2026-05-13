"""Tests for typed audit snapshot builders."""

from __future__ import annotations

import json
from uuid import uuid4

from app.models.domain import Measurement, MeasurementType, MetricMapping, Unit
from app.services.audit_snapshots import mapping_snapshot, measurement_snapshot


def test_measurement_state_round_trips_through_json():
    """Measurement snapshots should be JSON-safe and preserve typed fields."""
    measurement_type_id = uuid4()
    measurement = Measurement(
        id=uuid4(),
        measurement_type_id=measurement_type_id,
        measurement_type_version=7,
        time_hours=3.5,
        quality="suspect",
        value_numeric=1.25,
        measurement_metadata={
            "variable_name": "od600",
            "nested": {"flag": True, "threshold": 1.0},
        },
    )

    snapshot = measurement_snapshot(measurement)
    restored = json.loads(json.dumps(snapshot, sort_keys=True))

    assert restored == {
        "id": str(measurement.id),
        "quality": "suspect",
        "value_numeric": 1.25,
        "value_text": None,
        "value_json": None,
        "measurement_metadata": {
            "variable_name": "od600",
            "nested": {"flag": True, "threshold": 1.0},
        },
        "measurement_type_id": str(measurement_type_id),
        "measurement_type_version": 7,
    }


def test_mapping_state_round_trips_through_json():
    """Mapping snapshots should be JSON-safe and preserve metric/unit identity."""
    metric = MeasurementType(
        id=uuid4(),
        code="od600",
        name="OD600",
        data_type="numeric",
    )
    unit = Unit(
        id=uuid4(),
        symbol="AU",
        name="absorbance unit",
        unit_type="dimensionless",
    )
    mapping = MetricMapping(
        id=uuid4(),
        data_source_id=uuid4(),
        column_name="OD 600 (AU)",
        measurement_type_id=metric.id,
        unit_id=unit.id,
        resolution_method="manual",
        confidence=100.0,
        candidates_json=[{"code": "od600", "confidence": 100.0}],
        is_confirmed=True,
    )

    snapshot = mapping_snapshot(mapping, metric=metric, unit=unit)
    restored = json.loads(json.dumps(snapshot, sort_keys=True))

    assert restored == {
        "id": str(mapping.id),
        "data_source_id": str(mapping.data_source_id),
        "column_name": "OD 600 (AU)",
        "measurement_type_id": str(metric.id),
        "measurement_type_code": "od600",
        "unit_id": str(unit.id),
        "unit_symbol": "AU",
        "resolution_method": "manual",
        "confidence": 100.0,
        "candidates": [{"code": "od600", "confidence": 100.0}],
        "is_confirmed": True,
    }
