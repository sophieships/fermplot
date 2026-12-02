"""Ingestion writes the mapping and the source-unit values on the channel rows of a generation."""

from __future__ import annotations

from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import (
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.initiating_authority import host_operator
from app.services.measurement_channels import write_generation_channels
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

CSV = (
    "Time (h),Glucose (mg/L),Lactate (g/L),OD 600\n"
    "0,1000,0.5,0.1\n1,1100,0.6,0.2\n2,1150,0.7,0.3\n4,1200,0.8,0.4\n"
)
REPORTED_GLUCOSE = [1000.0, 1100.0, 1150.0, 1200.0]


@pytest.fixture
def api_key(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _ingest(client, api_key) -> dict:
    detail = ingest(client, api_key, "units.csv", CSV, create_run("source values"))
    assert detail["status"] == "completed", detail
    return detail


def _channels(job_id) -> dict[str, MeasurementChannel]:
    with SessionLocal() as db:
        return {
            channel.column_name: channel
            for channel in db.scalars(
                select(MeasurementChannel).where(
                    MeasurementChannel.ingestion_job_id == UUID(str(job_id))
                )
            )
        }


def _normalized_mappings(job_id) -> dict[str, set]:
    with SessionLocal() as db:
        mappings: dict[str, set] = {}
        for column, mapping_id in db.execute(
            select(MetricMapping.column_name, MeasurementNormalized.metric_mapping_id)
            .join(MetricMapping, MetricMapping.id == MeasurementNormalized.metric_mapping_id)
            .where(MeasurementNormalized.job_id == UUID(str(job_id)))
        ):
            mappings.setdefault(column, set()).add(mapping_id)
        return mappings


def test_a_converted_channel_holds_the_values_the_source_reported(client, api_key):
    detail = _ingest(client, api_key)

    channels = _channels(detail["id"])

    glucose = channels["Glucose (mg/L)"]
    assert glucose.source_unit_id is not None
    assert glucose.source_unit_id != glucose.unit_id
    assert glucose.row_index == [0, 1, 2, 3]
    assert glucose.source_value == REPORTED_GLUCOSE
    assert glucose.value == pytest.approx([1.0, 1.1, 1.15, 1.2])


def _adopt_tenths_of_a_degree() -> None:
    with SessionLocal() as db:
        celsius = db.query(Unit).filter(Unit.symbol == "C").one()
        tenth = Unit(
            id=uuid4(),
            symbol="dC",
            name="tenth of a degree Celsius",
            unit_type=celsius.unit_type,
            base_unit_id=celsius.id,
        )
        tenth.set_conversion_factor(Fraction(1, 10))
        db.add(tenth)
        db.flush()
        temperature = db.query(MeasurementType).filter(MeasurementType.code == "temperature").one()
        temperature.default_unit_id = tenth.id
        db.commit()


def test_a_cell_that_held_no_number_has_no_source_value(client, api_key, ambr_station_zip):
    _adopt_tenths_of_a_degree()
    response = client.post(
        "/api/upload",
        data={"file_kind": "ambr250_station", "run_id": create_run("ambr"), "timezone": "UTC"},
        files={"file": ("station.zip", ambr_station_zip().read_bytes(), "application/zip")},
        headers=keyed({"X-Api-Key": api_key}),
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job.status == "completed"
        job_id = job.id

    converted = [channel for channel in _channels(job_id).values() if channel.source_value]

    assert {channel.unit_symbol for channel in converted} == {"dC"}
    with SessionLocal() as db:
        for channel in converted:
            cells = dict(
                db.execute(
                    select(MeasurementRaw.row_index, MeasurementRaw.value_numeric).where(
                        MeasurementRaw.job_id == job_id,
                        MeasurementRaw.column_name == channel.column_name,
                    )
                ).all()
            )
            assert channel.source_value == [cells[row] for row in channel.row_index]
            assert [reported is None for reported in channel.source_value] == [
                code != 0 for code in channel.value_condition
            ]
            assert [
                value
                for value, reported in zip(channel.value, channel.source_value, strict=True)
                if reported is not None
            ] == pytest.approx([cell * 10 for cell in channel.source_value if cell is not None])
    assert any(None in channel.source_value for channel in converted)


def test_a_channel_in_its_canonical_unit_or_without_a_source_unit_holds_no_source_values(
    client, api_key
):
    detail = _ingest(client, api_key)

    channels = _channels(detail["id"])

    lactate, density = channels["Lactate (g/L)"], channels["OD 600"]
    assert lactate.source_unit_id is not None
    assert lactate.source_unit_id == lactate.unit_id
    assert lactate.source_value is None
    assert density.source_unit_id is None
    assert density.source_value is None


def test_every_channel_names_the_mapping_its_normalized_rows_name(client, api_key):
    detail = _ingest(client, api_key)

    channels = _channels(detail["id"])

    assert len(channels) == 3
    assert {column: {channel.metric_mapping_id} for column, channel in channels.items()} == (
        _normalized_mappings(detail["id"])
    )


def test_a_reprocess_names_the_mappings_of_the_new_generation(client, api_key):
    detail = _ingest(client, api_key)
    first = _channels(detail["id"])
    with SessionLocal() as db:
        enqueue_reprocess_job(
            db,
            host_operator("channel-test", INGEST_WORKSPACE_ID),
            data_source_id=detail["data_source_id"],
            actor="channel-test",
        )
        db.commit()
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job.status == "completed"

    channels = _channels(job.id)

    assert _channels(detail["id"]) == {}
    assert {column: {channel.metric_mapping_id} for column, channel in channels.items()} == (
        _normalized_mappings(job.id)
    )
    assert all(
        channel.metric_mapping_id != first[column].metric_mapping_id
        for column, channel in channels.items()
    )
    assert channels["Glucose (mg/L)"].source_value == REPORTED_GLUCOSE


def test_a_channel_whose_points_name_two_mappings_is_refused(client, api_key):
    detail = _ingest(client, api_key)
    job_id = UUID(detail["id"])
    with SessionLocal() as db:
        normalized = db.scalars(
            select(MeasurementNormalized).where(MeasurementNormalized.job_id == job_id)
        ).all()
        curated = db.scalars(
            select(Measurement).where(Measurement.ingestion_job_id == job_id)
        ).all()
        last = max(
            (point for point in curated if point.observation_origin["column_name"] == "OD 600"),
            key=lambda point: point.observation_origin["row_index"],
        )
        strayed = next(row for row in normalized if row.id == last.normalized_measurement_id)
        named, other = strayed.metric_mapping_id, uuid4()
        with db.no_autoflush:
            strayed.metric_mapping_id = other

            with pytest.raises(ValueError, match="metric_mapping_id") as refused:
                write_generation_channels(db, job_id, curated, normalized)

        db.rollback()
    assert str(named) in str(refused.value)
    assert str(other) in str(refused.value)
    assert "row 3" in str(refused.value)
