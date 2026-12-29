"""Ingestion writes channel rows directly for every generation."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select

from app.api.endpoints import upload
from app.core.elapsed import elapsed_hours
from app.core.source_interpretation import current_interpretation
from app.db.database import SessionLocal
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CHANNEL_VALUE_CONDITION_CODES,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Run,
    Unit,
)
from app.services import measurement_channels
from app.services.audit_context import AuditContext
from app.services.correction_service import CorrectionService
from app.services.curation.points import read_points
from app.services.curation_replay import load_replay_actions
from app.services.curation_target_identity import SourceCell
from app.services.initiating_authority import host_operator
from app.services.run_temporal_boundaries import declare_run_origin
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    create_run,
    ingest,
    keyed,
    prepare_ingest_env,
)

pytestmark = pytest.mark.integration

SAMPLE_DATA = Path(__file__).resolve().parents[1] / "sample-data"
BIOPROCESS = (
    SAMPLE_DATA / "v3" / "company_history_preview" / ("run_300003_fp_mab_310_redwood_0003.csv")
)
NEGATIVE_GLUCOSE = SAMPLE_DATA / "v2" / "qa" / "run_1005_negative_glucose.csv"
RANGE_EXCURSION = SAMPLE_DATA / "v2" / "qa" / "run_1006_range_excursion.csv"
AMBR_UNITS = {"temperature": "C", "ph": "pH", "do": "%"}


@pytest.fixture
def auth(requires_postgres, monkeypatch, tmp_path):
    return prepare_ingest_env(monkeypatch, tmp_path)


def _ingest(client, auth, path: Path, run_id: str | None = None) -> dict:
    detail = ingest(client, auth, path.name, path.read_text(), run_id or create_run(path.stem))
    assert detail["status"] == "completed", detail
    return detail


def _ingest_text(client, auth, name: str, content: str) -> dict:
    detail = ingest(client, auth, name, content, create_run(name))
    assert detail["status"] == "completed", detail
    return detail


def _channels(source_id) -> list[MeasurementChannel]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(MeasurementChannel)
                .where(MeasurementChannel.data_source_id == UUID(str(source_id)))
                .order_by(
                    MeasurementChannel.acquisition_source_segment_id,
                    MeasurementChannel.chunk_no,
                )
            ).all()
        )


def _snapshot(source_id) -> dict[tuple[UUID, int], tuple]:
    out = {}
    for ch in _channels(source_id):
        n = ch.point_count
        points = [
            (
                ch.row_index[i],
                ch.time_hours[i],
                "NaN" if math.isnan(ch.value[i]) else ch.value[i],
                CHANNEL_VALUE_CONDITION_CODES[(ch.value_condition or [0] * n)[i]],
                CHANNEL_QUALITY_CODES[(ch.quality or [0] * n)[i]],
                (ch.flag_detail or {}).get(str(ch.row_index[i])),
                (ch.ts_utc or [None] * n)[i],
            )
            for i in range(n)
        ]
        summary = (
            ch.point_count,
            ch.first_time_hours,
            ch.last_time_hours,
            ch.min_value,
            ch.max_value,
            ch.last_value,
        )
        out[(ch.acquisition_source_segment_id, ch.chunk_no)] = (points, summary)
    return out


def _assert_no_curation(source_id) -> None:
    with SessionLocal() as db:
        source = db.get_one(DataSource, UUID(str(source_id)))
        assert load_replay_actions(db, data_source=source) == []


@pytest.mark.parametrize("path", [BIOPROCESS, NEGATIVE_GLUCOSE], ids=["bioprocess", "flagged"])
def test_every_channel_stores_the_curated_points_of_its_generation(client, auth, path):
    detail = _ingest(client, auth, path)
    _assert_no_curation(detail["data_source_id"])

    channels = _channels(detail["data_source_id"])

    assert channels
    assert {ch.ingestion_job_id for ch in channels} == {UUID(detail["id"])}
    assert (
        sum(ch.point_count for ch in channels) == detail["step_details"]["curate"]["rows_curated"]
    )
    if path is NEGATIVE_GLUCOSE:
        assert any(channel.flag_detail for channel in channels)
        assert any(channel.quality for channel in channels)


def test_plain_csv_ingests_with_unrelated_interpretation_options(client, auth, monkeypatch):
    monkeypatch.setattr(
        upload,
        "current_interpretation",
        lambda kind, timezone: replace(
            current_interpretation(kind, timezone), options='{"label":"pilot"}'
        ),
    )

    detail = _ingest_text(
        client, auth, "readings.csv", "Time (h),Temperature (C),pH\n0,30,7.1\n1,32,7.2\n"
    )

    with SessionLocal() as db:
        rows = db.execute(
            select(MeasurementType.code, MeasurementChannel.time_hours, MeasurementChannel.value)
            .join(MeasurementChannel, MeasurementChannel.measurement_type_id == MeasurementType.id)
            .where(MeasurementChannel.ingestion_job_id == UUID(detail["id"]))
            .order_by(MeasurementType.code)
        ).all()
    readings = [
        (code, t, v) for code, times, values in rows for t, v in zip(times, values, strict=True)
    ]
    assert readings == [
        ("ph", 0, 7.1),
        ("ph", 1, 7.2),
        ("temperature", 0, 30),
        ("temperature", 1, 32),
    ]


def test_non_finite_points_keep_their_condition_in_the_channel(client, auth, ambr_station_zip):
    with SessionLocal() as db:
        units = {unit.symbol: unit.id for unit in db.query(Unit).all()}
        for code, symbol in AMBR_UNITS.items():
            db.query(MeasurementType).filter(
                MeasurementType.code == code
            ).one().default_unit_id = units[symbol]
        db.commit()
    response = client.post(
        "/api/upload",
        data={"file_kind": "ambr250_station", "run_id": create_run("ambr"), "timezone": "UTC"},
        files={"file": ("station.zip", ambr_station_zip().read_bytes(), "application/zip")},
        headers=keyed({"Authorization": auth}),
    )
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job.status == "completed"
        detail = {"id": job.id, "data_source_id": job.data_source_id}
    _assert_no_curation(detail["data_source_id"])

    channels = _channels(detail["data_source_id"])
    assert channels and all(channel.value_condition for channel in channels)
    assert all(channel.ts_utc for channel in channels)


def _mark_invalid(source_id, column_name: str, row_index: int) -> None:
    with SessionLocal() as db:
        CorrectionService(db, workspace_id=INGEST_WORKSPACE_ID).mark_invalid(
            [SourceCell(UUID(str(source_id)), column_name, row_index)],
            ctx=AuditContext(actor_name="channel-test", source="test"),
            reason="Probe fault",
        )
        db.commit()


def _reprocess(source_id) -> IngestionJob:
    with SessionLocal() as db:
        enqueue_reprocess_job(
            db,
            host_operator("channel-test", INGEST_WORKSPACE_ID),
            data_source_id=str(source_id),
            actor="channel-test",
        )
        db.commit()
    with SessionLocal() as db:
        job = IngestionWorker(db, heartbeat_session_factory=None).run_once()
        assert job.status == "completed"
        return job


def test_a_reprocess_leaves_one_uncurated_generation_of_channel_rows(client, auth):
    detail = _ingest(client, auth, RANGE_EXCURSION)
    source_id = detail["data_source_id"]
    first = _snapshot(source_id)
    _mark_invalid(source_id, "OD 600", 0)

    job = _reprocess(source_id)

    assert {channel.ingestion_job_id for channel in _channels(source_id)} == {job.id}
    assert _snapshot(source_id) == first
    cell = SourceCell(UUID(source_id), "OD 600", 0)
    with SessionLocal() as db:
        assert read_points(db, INGEST_WORKSPACE_ID, [cell])[cell].quality == "bad"
        assert db.get_one(IngestionJob, UUID(detail["id"])).status == "superseded"


def _timestamp_csv(start: datetime, count: int) -> str:
    step = timedelta(minutes=37, seconds=11, microseconds=123457)
    return "Timestamp,OD 600,pH\n" + "".join(
        f"{(start + step * i).isoformat()},{0.1 + i / 7},{7 - i / 11}\n" for i in range(count)
    )


def _assert_in_frame(source_id, origin: datetime) -> list[list[float]]:
    """Check every point's hours against its instant, and return the hours of each channel."""
    channels = _channels(source_id)
    for channel in channels:
        assert channel.time_hours == [elapsed_hours(stamp, origin) for stamp in channel.ts_utc]
        assert (channel.first_time_hours, channel.last_time_hours, channel.last_value) == (
            channel.time_hours[0],
            channel.time_hours[-1],
            channel.value[-1],
        )
    return [channel.time_hours for channel in channels]


def test_channel_times_follow_every_change_of_run_origin(client, auth):
    run_id = create_run("channel origin")
    start = datetime(2025, 1, 2, 8, 0, 13, 500001, tzinfo=UTC)
    late = ingest(client, auth, "late.csv", _timestamp_csv(start, 9), run_id)
    relative = ingest(
        client, auth, "relative.csv", "Time (h),OD 600\n0,0.1\n0.37,0.2\n1.5,0.4\n", run_id
    )
    assert _assert_in_frame(late["data_source_id"], start)[0][0] == 0.0

    earlier = start - timedelta(hours=5.3)
    ingest(client, auth, "early.csv", _timestamp_csv(earlier, 3), run_id)
    _assert_in_frame(late["data_source_id"], earlier)

    declared = start - timedelta(days=1, seconds=7.25)
    with SessionLocal() as db:
        declare_run_origin(db, db.get(Run, UUID(run_id)), declared)
        db.commit()
    settled = _assert_in_frame(late["data_source_id"], declared)
    assert len(settled) == 2

    with SessionLocal() as db:
        declare_run_origin(db, db.get(Run, UUID(run_id)), declared + timedelta(microseconds=1))
        db.commit()
    assert [channel.time_hours for channel in _channels(late["data_source_id"])] == settled
    assert {
        (channel.time_source, channel.ts_utc, tuple(channel.time_hours))
        for channel in _channels(relative["data_source_id"])
    } == {("projected", None, (0.0, 0.37, 1.5))}
    with SessionLocal() as db:
        assert db.get_one(DataSource, UUID(relative["data_source_id"])).origin_provenance == (
            "relative_frame"
        )


def test_a_rebase_restates_the_summary_of_a_channel_out_of_time_order(client, auth):
    run_id = create_run("unordered channel origin")
    start = datetime(2025, 1, 2, 8, tzinfo=UTC)
    rows = [(3, "0.7"), (0, "0.1"), (2, "0.5")]
    late = ingest(
        client,
        auth,
        "unordered.csv",
        "Timestamp,OD 600\n"
        + "".join(
            f"{(start + timedelta(hours=hours)).isoformat()},{cell}\n" for hours, cell in rows
        ),
        run_id,
    )
    assert late["status"] == "completed", late

    with SessionLocal() as db:
        declare_run_origin(db, db.get(Run, UUID(run_id)), start - timedelta(hours=10))
        db.commit()

    [channel] = _channels(late["data_source_id"])
    assert channel.time_hours == [13.0, 10.0, 12.0]
    assert (channel.first_time_hours, channel.last_time_hours, channel.last_value) == (
        10.0,
        13.0,
        0.7,
    )
    with SessionLocal() as db:
        run = db.get_one(Run, UUID(run_id))
        assert (run.run_end_ts_utc, run.duration_hours) == (start + timedelta(hours=3), 13.0)


def test_a_channel_above_the_chunk_size_is_split_between_source_rows(client, auth, monkeypatch):
    monkeypatch.setattr(measurement_channels, "CHUNK_POINTS", 2)
    detail = _ingest(client, auth, RANGE_EXCURSION)

    stored = _snapshot(detail["data_source_id"])
    by_segment: dict = {}
    for (segment, chunk_no), (points, _summary) in sorted(stored.items()):
        by_segment.setdefault(segment, []).append((chunk_no, points))
    for chunks in by_segment.values():
        assert [chunk_no for chunk_no, _ in chunks] == list(range(len(chunks)))
        row_indexes = [point[0] for _, points in chunks for point in points]
        assert row_indexes == sorted(set(row_indexes))
        assert all(len(points) == 2 for _, points in chunks[:-1])
    assert max(len(chunks) for chunks in by_segment.values()) > 1


def test_a_value_no_conversion_is_defined_on_does_not_split_its_channel(client, auth):
    detail = _ingest_text(
        client, auth, "gaps.csv", "Time (h),Glucose (mg/L)\n0,1000\n1,NaN\n2,\n4,1200\n"
    )

    (channel,) = _channels(detail["data_source_id"])
    with SessionLocal() as db:
        assert db.get_one(Unit, channel.unit_id).symbol == "g/L"
    assert channel.point_count == 2
    assert channel.value == [1.0, 1.2]
    assert channel.source_value == [1000.0, 1200.0]
