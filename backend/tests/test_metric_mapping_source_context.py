"""Mapping review reads each column's source context from its stored channel rows."""

import math
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import (
    CHANNEL_VALUE_CONDITION_CODES,
    MeasurementType,
    MetricMapping,
    Unit,
    ValueCondition,
)
from app.services.acquisitions import ensure_source_segment
from app.services.audit_snapshots import mapping_counts
from tests.upload_fixtures import ingested_channel_source, measurement_channel

pytestmark = pytest.mark.integration

BLANK = CHANNEL_VALUE_CONDITION_CODES.index(ValueCondition.BLANK)


@pytest.fixture
def review(guarded_database, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        suffix = uuid4().hex[:8]
        metric = MeasurementType(id=uuid4(), code=f"context-{suffix}", name="Context")
        canonical = Unit(id=uuid4(), symbol=f"g/L-{suffix}", name="canonical", unit_type="c")
        reported = Unit(id=uuid4(), symbol=f"mg/L-{suffix}", name="reported", unit_type="c")
        db.add_all([metric, canonical, reported])
        db.flush()
        lineage = ingested_channel_source(db, DEVELOPMENT_SANDBOX_ID)
        mappings = {
            column: MetricMapping(
                id=uuid4(),
                data_source_id=lineage.source.id,
                column_name=column,
                measurement_type_id=metric.id if column != "Setpoint" else None,
                resolution_method="manual" if column != "Setpoint" else "profile",
                ignore_reason="setpoint" if column == "Setpoint" else None,
            )
            for column in ("OD 600", "Glucose", "Temperature", "Setpoint")
        }
        db.add_all(mappings.values())
        db.flush()
        glucose, temperature = (
            ensure_source_segment(
                db,
                lineage.source,
                channel_key=column,
                channel_kind="parser_column",
                coordinate_frame="source_relative",
            )
            for column in ("Glucose", "Temperature")
        )
        db.add_all(
            [
                measurement_channel(
                    lineage,
                    metric.id,
                    metric_mapping_id=mappings["OD 600"].id,
                    time_hours=[0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
                    value=[0.1, math.nan, 0.3, 0.4, 0.5, 0.6],
                    value_condition=[0, BLANK, 0, 0, 0, 0],
                    row_index=[0, 1, 2, 3, 4, 5],
                    point_count=6,
                    first_time_hours=0.0,
                    last_time_hours=5.0,
                    min_value=0.1,
                    max_value=0.6,
                    last_value=0.6,
                ),
                measurement_channel(
                    lineage,
                    metric.id,
                    metric_mapping_id=mappings["OD 600"].id,
                    chunk_no=1,
                    time_hours=[6.0, 7.0],
                    value=[0.05, 0.9],
                    row_index=[6, 7],
                    point_count=2,
                    first_time_hours=6.0,
                    last_time_hours=7.0,
                    min_value=0.05,
                    max_value=0.9,
                    last_value=0.9,
                ),
                measurement_channel(
                    lineage,
                    metric.id,
                    metric_mapping_id=mappings["Glucose"].id,
                    acquisition_id=glucose.acquisition_id,
                    acquisition_source_segment_id=glucose.id,
                    column_name="Glucose",
                    unit_id=canonical.id,
                    source_unit_id=reported.id,
                    unit_resolution="resolved",
                    value=[1.0, 2.0, 4.0],
                    source_value=[1000.0, 2000.0, 4000.0],
                    min_value=1.0,
                    max_value=4.0,
                    last_value=4.0,
                ),
                measurement_channel(
                    lineage,
                    metric.id,
                    metric_mapping_id=mappings["Temperature"].id,
                    acquisition_id=temperature.acquisition_id,
                    acquisition_source_segment_id=temperature.id,
                    column_name="Temperature",
                    unit_id=canonical.id,
                    source_unit_id=reported.id,
                    unit_resolution="resolved",
                    value=[37.0, 38.0, 39.0],
                    source_value=None,
                    min_value=37.0,
                    max_value=39.0,
                    last_value=39.0,
                ),
            ]
        )
        db.commit()
        yield db, lineage.source.id, mappings, reported.symbol
    engine.dispose()


def _contexts(source_id) -> dict[str, dict]:
    with TestClient(app) as client:
        response = client.get(f"/api/data-sources/{source_id}/metric-mappings")
    assert response.status_code == 200, response.text
    return {
        mapping["original_column"]: mapping["source_data_context"]
        for mapping in response.json()["mappings"]
    }


def test_a_column_reports_its_stored_points_across_chunks(review):
    _, source_id, _, _ = review

    context = _contexts(source_id)["OD 600"]

    assert (context["raw_count"], context["unit_raw_values"]) == (8, [])
    assert (context["time_hours_min"], context["time_hours_max"]) == (0.0, 7.0)
    assert (context["value_numeric_min"], context["value_numeric_max"]) == (0.05, 0.9)
    assert [
        (sample["row_index"], sample["time_hours"], sample["value_numeric"])
        for sample in context["sample_values"]
    ] == [(0, 0.0, 0.1), (1, 1.0, None), (2, 2.0, 0.3), (3, 3.0, 0.4), (4, 4.0, 0.5)]


def test_a_converted_column_reports_the_values_and_unit_the_source_gave(review):
    _, source_id, _, reported_symbol = review

    context = _contexts(source_id)["Glucose"]

    assert context["unit_raw_values"] == [reported_symbol]
    assert (context["value_numeric_min"], context["value_numeric_max"]) == (1000.0, 4000.0)
    assert [
        (sample["value_numeric"], sample["unit_raw"]) for sample in context["sample_values"]
    ] == [(1000.0, reported_symbol), (2000.0, reported_symbol), (4000.0, reported_symbol)]


def test_a_converted_column_stored_without_source_values_reports_no_reported_value(review):
    _, source_id, _, reported_symbol = review

    context = _contexts(source_id)["Temperature"]

    assert (context["raw_count"], context["unit_raw_values"]) == (3, [reported_symbol])
    assert (context["value_numeric_min"], context["value_numeric_max"]) == (None, None)
    assert [
        (sample["row_index"], sample["value_numeric"], sample["unit_raw"])
        for sample in context["sample_values"]
    ] == [(0, None, reported_symbol), (1, None, reported_symbol), (2, None, reported_symbol)]


def test_a_column_without_channel_rows_reports_no_points(review):
    _, source_id, _, _ = review

    context = _contexts(source_id)["Setpoint"]

    assert context["raw_count"] is None
    assert context["sample_values"] == []
    assert context["time_hours_min"] is None


def test_remap_counts_are_the_points_stored_for_the_column_and_its_mapping(review):
    db, _, mappings, _ = review

    assert mapping_counts(db, mappings["OD 600"]) == {"raw_rows": 8, "curated_rows": 8}
    assert mapping_counts(db, mappings["Setpoint"]) == {"raw_rows": 0, "curated_rows": 0}
