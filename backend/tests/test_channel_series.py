"""Native series read from channel rows: curated points, identity, stitching and filters."""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import Measurement, MeasurementChannel
from app.services import measurement_channels
from app.services.channel_series import read_channel_series
from tests.test_curation_reprocess import _upload_and_ingest
from tests.test_point_override_writes import GLUCOSE, Curation, _cell
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, prepare_catalog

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


def _points(read) -> dict[tuple[str, int], tuple[float, str]]:
    return {
        (point.column_name, point.row_index): (point.value, point.quality)
        for series in read.series
        for point in map(series.points.point, range(len(series.points)))
    }


def _curated_rows(run_id: str) -> dict[tuple[str, int], tuple[float, str]]:
    with SessionLocal() as db:
        return {
            (row.observation_origin["column_name"], row.observation_origin["row_index"]): (
                row.value_numeric,
                row.quality,
            )
            for row in db.scalars(select(Measurement).where(Measurement.run_id == UUID(run_id)))
            if row.observation_origin["column_name"] == GLUCOSE
        }


@pytest.mark.integration
def test_points_are_the_curated_rows_after_marks_edits_and_a_reversal(ingested, actor):
    payload, curation = ingested
    source_id = payload["data_source_id"]
    first, second = _cell(source_id, GLUCOSE, 0), _cell(source_id, GLUCOSE, 1)
    curation.mark("mark-invalid", first)
    edit_id = curation.edit(first, 14.0)
    curation.mark("mark-suspect", first, second)
    curation.edit(second, 15.5)
    curation.reverse(edit_id)

    points = _points(_read(actor, payload["run_id"], qualities=EVERY_QUALITY))

    assert points[(GLUCOSE, 0)] == (13.0, "bad")
    assert points[(GLUCOSE, 1)] == (15.5, "suspect")
    assert points == _curated_rows(payload["run_id"])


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
    curation.mark("mark-invalid", _cell(payload["data_source_id"], GLUCOSE, 0))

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
