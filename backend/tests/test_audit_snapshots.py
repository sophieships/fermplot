"""Tests for typed audit snapshot builders."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest

from app.models.domain import Measurement, MeasurementType, MetricMapping, Unit
from app.services.audit_snapshots import (
    mapping_snapshot,
    measurement_snapshot,
    restore_mapping_state,
)


def test_measurement_state_round_trips_through_json():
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
        unit_resolution="resolved",
        unit_symbol_raw="AU",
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
        "unit_resolution": "resolved",
        "unit_symbol_raw": "AU",
        "resolution_method": "manual",
        "confidence": 100.0,
        "candidates": [{"code": "od600", "confidence": 100.0}],
        "is_confirmed": True,
        "ignore_reason": None,
    }


KEPT_UNIT, RESTORED_UNIT = uuid4(), uuid4()


@pytest.mark.parametrize(
    ("current", "restored_unit", "expected"),
    [
        (("resolved", KEPT_UNIT), None, (None, "absent")),
        (("absent", None), RESTORED_UNIT, (RESTORED_UNIT, "resolved")),
        (("explicit_unresolved", None), None, (None, "explicit_unresolved")),
        (("absent_default", KEPT_UNIT), RESTORED_UNIT, (RESTORED_UNIT, "absent_default")),
    ],
)
def test_a_snapshot_without_unit_state_restores_a_state_that_fits_its_unit(
    current, restored_unit, expected
):
    state, unit_id = current
    mapping = MetricMapping(id=uuid4(), unit_id=unit_id, unit_resolution=state)
    legacy = {
        "measurement_type_id": None,
        "unit_id": str(restored_unit) if restored_unit else None,
        "resolution_method": "fuzzy",
        "confidence": 50.0,
        "candidates": [],
        "is_confirmed": False,
    }

    restore_mapping_state(mapping, legacy)

    assert (mapping.unit_id, mapping.unit_resolution) == expected
