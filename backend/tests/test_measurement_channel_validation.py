"""Unit tests for in-memory channel-point validation before writing measurement_channels."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.domain import ValueCondition
from app.services.measurement_channels import ChannelPoint, write_generation_channels


def _point(**overrides: Any) -> ChannelPoint:
    base: dict[str, Any] = {
        "workspace_id": uuid4(),
        "run_id": uuid4(),
        "data_source_id": uuid4(),
        "acquisition_id": uuid4(),
        "acquisition_source_segment_id": uuid4(),
        "row_index": 0,
        "column_name": "OD 600",
        "measurement_type_id": uuid4(),
        "measurement_type_version": 1,
        "variable_name": "od600",
        "variable_display_name": "OD 600",
        "unit_symbol": "AU",
        "unit_id": None,
        "source_unit_id": None,
        "unit_resolution": "absent",
        "unit_evidence": None,
        "metric_mapping_id": None,
        "time_hours": 1.0,
        "ts_utc": datetime(2026, 1, 1, 1, 0, tzinfo=UTC),
        "time_source": "timestamp",
        "timezone": "UTC",
        "value_numeric": 1.25,
        "original_value": 1.25,
        "value_condition": ValueCondition.FINITE.value,
        "quality": "good",
    }
    base.update(overrides)
    return ChannelPoint(**base)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"row_index": -1}, "row_index"),
        ({"time_hours": float("nan")}, "time_hours"),
        ({"time_hours": float("inf")}, "time_hours"),
        ({"value_condition": ValueCondition.FINITE.value, "value_numeric": None}, "finite"),
        (
            {"value_condition": ValueCondition.FINITE.value, "value_numeric": float("inf")},
            "finite",
        ),
        ({"value_condition": ValueCondition.BLANK.value, "value_numeric": 12.0}, "cannot carry"),
    ],
)
def test_write_generation_channels_rejects_invalid_point_invariants(overrides, match):
    with pytest.raises(ValueError, match=match):
        write_generation_channels(Session(), uuid4(), [_point(**overrides)])


def test_write_generation_channels_rejects_duplicate_row_index_in_segment():
    shared = {
        "workspace_id": uuid4(),
        "run_id": uuid4(),
        "data_source_id": uuid4(),
        "acquisition_id": uuid4(),
        "acquisition_source_segment_id": uuid4(),
        "measurement_type_id": uuid4(),
    }
    first = _point(
        **shared, row_index=3, time_hours=1.0, ts_utc=datetime(2026, 1, 1, 1, tzinfo=UTC)
    )
    second = _point(
        **shared, row_index=3, time_hours=2.0, ts_utc=datetime(2026, 1, 1, 2, tzinfo=UTC)
    )
    with pytest.raises(ValueError, match="Duplicate"):
        write_generation_channels(Session(), uuid4(), [first, second])


def test_write_generation_channels_rejects_duplicate_physical_instant():
    shared = {
        "workspace_id": uuid4(),
        "run_id": uuid4(),
        "data_source_id": uuid4(),
        "acquisition_id": uuid4(),
        "acquisition_source_segment_id": uuid4(),
        "measurement_type_id": uuid4(),
    }
    ts = datetime(2026, 1, 1, 1, 0, tzinfo=UTC)
    first = _point(**shared, row_index=0, time_hours=1.0, ts_utc=ts)
    second = _point(**shared, row_index=1, time_hours=1.0, ts_utc=ts)
    with pytest.raises(ValueError, match="Duplicate"):
        write_generation_channels(Session(), uuid4(), [first, second])
