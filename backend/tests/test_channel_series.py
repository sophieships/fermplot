"""Native series read from channel rows: curated points, identity, stitching and filters."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementChannel, MeasurementNormalized
from app.services import measurement_channels
from app.services.channel_series import read_channel_series
from tests.channel_eligibility_fixtures import rewrite_run_channels
from tests.retained_execution_fixtures import shifted_column
from tests.test_curation_reprocess import _point, _upload_and_ingest
from tests.test_point_override_writes import GLUCOSE, Curation
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    authorize_ingest_api_key,
    prepare_catalog,
)

EVERY_QUALITY = ["good", "suspect", "bad", "unknown"]


@pytest.fixture
def ingested(requires_postgres, client, monkeypatch, tmp_path: Path):
    prepare_catalog()
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)
    return payload, Curation(client, monkeypatch)


@pytest.fixture
def actor(principal_factory):
    return principal_factory("viewer", workspace_id=INGEST_WORKSPACE_ID)


def _read(actor, run_id: str, **selection):
    with SessionLocal() as db:
        return read_channel_series(db, actor, run_ids=[run_id], **selection)


def _split_glucose(run_id: str, *, bad_with_unit: bool = False) -> None:
    """Give glucose row 0 a column of its own and drop the unit of the channel stored first."""
    with SessionLocal() as db:
        rows = db.scalars(select(Measurement).where(Measurement.run_id == UUID(run_id))).all()
        first = next(
            row
            for row in rows
            if row.observation_origin["column_name"] == GLUCOSE and row.time_hours == 0
        )
        normalized = db.get(MeasurementNormalized, first.normalized_measurement_id)
        moved = shifted_column(db, first, normalized.original_unit_id)
        glucose = [moved] + [
            row
            for row in rows
            if row is not first and row.measurement_type_id == moved.measurement_type_id
        ]
        unitless = min(row.acquisition_source_segment_id for row in glucose)
        for row in glucose:
            if row.acquisition_source_segment_id == unitless:
                row.unit_id = None
                db.get(MeasurementNormalized, row.normalized_measurement_id).unit_id = None
            elif bad_with_unit:
                row.quality = "bad"
        rewrite_run_channels(db, UUID(run_id))
        db.commit()


def _points(read) -> dict[tuple[str, int], tuple[float, str]]:
    return {
        (point.column_name, point.row_index): (point.value, point.quality)
        for series in read.series
        for point in map(series.points.point, range(len(series.points)))
    }


@pytest.mark.integration
def test_points_carry_the_overrides_after_marks_edits_and_a_reversal(ingested, actor):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    first, second = _point(source_id, GLUCOSE, 0), _point(source_id, GLUCOSE, 1)
    curation.mark("mark-invalid", first)
    edit_id = curation.edit(first, 14.0)
    curation.mark("mark-suspect", first, second)
    curation.edit(second, 15.5)
    curation.reverse(edit_id)

    points = _points(_read(actor, payload["run_id"], qualities=EVERY_QUALITY))

    assert points[(GLUCOSE, 0)] == (13.0, "suspect")
    assert points[(GLUCOSE, 1)] == (15.5, "suspect")


@pytest.mark.integration
def test_point_names_the_generation_and_source_cell_it_was_read_from(ingested, actor):
    payload, _curation = ingested

    read = _read(actor, payload["run_id"])

    with SessionLocal() as db:
        stored = {
            (str(row.ingestion_job_id), repr(sorted(row.observation_origin.items()))): (
                row.time_hours,
                row.value_numeric,
            )
            for row in db.scalars(
                select(Measurement).where(Measurement.run_id == UUID(payload["run_id"]))
            )
            if row.observation_origin["column_name"] == GLUCOSE
        }
    assert stored
    assert {
        (str(point.ingestion_job_id), repr(sorted(point.observation_origin.items()))): (
            point.time_hours,
            point.value,
        )
        for series in read.series
        for point in map(series.points.point, range(len(series.points)))
    } == stored


@pytest.mark.integration
def test_chunks_of_one_column_read_as_one_series(
    requires_postgres, client, monkeypatch, tmp_path: Path, actor
):
    monkeypatch.setattr(measurement_channels, "CHUNK_POINTS", 1)
    prepare_catalog()
    payload = _upload_and_ingest(client, monkeypatch, tmp_path)

    read = _read(actor, payload["run_id"])

    with SessionLocal() as db:
        chunks = db.scalars(
            select(MeasurementChannel.chunk_no).where(
                MeasurementChannel.run_id == UUID(payload["run_id"]),
                MeasurementChannel.column_name == GLUCOSE,
            )
        ).all()
    assert sorted(chunks) == [0, 1]
    [glucose] = [series for series in read.series if len(series.points)]
    assert {source.column_name for source in glucose.points.sources} == {GLUCOSE}
    assert glucose.points.time_hours.tolist() == [0.0, 2.0]
    assert glucose.points.value.tolist() == [13.0, 15.0]
    assert glucose.points.row_index.tolist() == [0, 1]


@pytest.mark.integration
def test_unselected_quality_leaves_the_point_out_and_counts_it(ingested, actor):
    payload, curation = ingested
    curation.mark("mark-invalid", _point(payload["data_source_id"], GLUCOSE, 0))

    read = _read(actor, payload["run_id"], qualities=["good"])

    assert (GLUCOSE, 0) not in _points(read)
    assert (GLUCOSE, 1) in _points(read)
    assert [(exclusion.quality, exclusion.count) for exclusion in read.quality_exclusions] == [
        ("bad", 1)
    ]


@pytest.mark.integration
def test_hour_window_keeps_only_the_points_inside_it(ingested, actor):
    payload, _curation = ingested

    read = _read(actor, payload["run_id"], start_hours=1.0, end_hours=2.0)

    assert {cell[1] for cell in _points(read)} == {1}


@pytest.mark.integration
def test_a_series_without_a_unit_reads_after_one_with_a_unit_whatever_the_storage_order(
    ingested, actor
):
    payload, _curation = ingested
    _split_glucose(payload["run_id"])

    read = _read(actor, payload["run_id"])

    assert [
        series.identity.unit_id is None
        for series in read.series
        if series.identity.variable_name == "glucose"
    ] == [False, True]


@pytest.mark.integration
def test_missing_series_of_one_acquisition_list_the_one_with_a_unit_first(
    ingested, client, monkeypatch
):
    payload, _curation = ingested
    _split_glucose(payload["run_id"], bad_with_unit=True)
    api_key = f"channel-series-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, api_key)

    response = client.post(
        "/api/runs/compare",
        json={
            "series_representation": "acquisition-v1",
            "run_ids": [payload["run_id"]],
            "metrics": ["glucose"],
            "quality": ["good"],
        },
        headers={"X-Api-Key": api_key},
    )

    assert response.status_code == 200, response.text
    assert [
        (entry["descriptor"]["unit_id"] is None, entry["reason"])
        for entry in response.json()["missing_series"]
    ] == [(False, "no_numeric_measurements"), (True, "ineligible_observations")]
