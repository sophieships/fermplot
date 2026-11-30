"""Tests for typed audit snapshot builders."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType, MetricMapping, Unit
from app.services.audit_snapshots import mapping_snapshot, restore_mapping_state
from app.services.curation.points import CurationPoint
from app.services.curation_target_identity import SourceCell
from app.services.unit_resolution import UnitResolver


def test_measurement_state_round_trips_through_json():
    measurement_type_id = uuid4()
    point = CurationPoint(
        cell=SourceCell(uuid4(), "OD 600", 4),
        run_id=uuid4(),
        measurement_type_id=measurement_type_id,
        measurement_type_version=7,
        unit="AU",
        quality="suspect",
        value=1.25,
    )

    snapshot = point.snapshot()
    restored = json.loads(json.dumps(snapshot, sort_keys=True))

    assert restored == {
        "data_source_id": str(point.cell.data_source_id),
        "column_name": "OD 600",
        "row_index": 4,
        "quality": "suspect",
        "value_numeric": 1.25,
        "measurement_type_id": str(measurement_type_id),
        "measurement_type_version": 7,
        "unit": "AU",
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
        unit_origin="mapping",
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
        "unit_origin": "mapping",
        "unit_resolution": "resolved",
        "unit_symbol_raw": "AU",
        "resolution_method": "manual",
        "confidence": 100.0,
        "candidates": [{"code": "od600", "confidence": 100.0}],
        "is_confirmed": True,
        "ignore_reason": None,
    }
    mapping.unit_origin = "header"
    with Session() as db:
        restore_mapping_state(db, mapping, restored)
    assert mapping.unit_origin == "mapping"


KEPT_UNIT, RESTORED_UNIT = uuid4(), uuid4()


@pytest.mark.parametrize(
    ("current", "restored_unit", "expected"),
    [
        (("resolved", KEPT_UNIT), None, (None, "absent", None)),
        (("absent", None), RESTORED_UNIT, (None, "explicit_unresolved", None)),
        (("explicit_unresolved", None), None, (None, "explicit_unresolved", None)),
        (
            ("absent_default", KEPT_UNIT),
            RESTORED_UNIT,
            (RESTORED_UNIT, "absent_default", "metric_default"),
        ),
    ],
)
def test_a_snapshot_without_unit_state_restores_a_state_that_fits_its_unit(
    current, restored_unit, expected, monkeypatch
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

    monkeypatch.setattr(
        "app.services.audit_snapshots.load_unit_resolver", lambda _: UnitResolver([])
    )
    with Session() as db:
        restore_mapping_state(db, mapping, legacy)

    assert (mapping.unit_id, mapping.unit_resolution, mapping.unit_origin) == expected
