import json
from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.layout_profile import canonical_json, select_series
from app.db.database import engine
from app.models.domain import MeasurementRaw
from app.services import source_file_preview
from tests.layout_profile_fixtures import SAMPLE_CODE, SERIES_KEY, analyte, timestamp, value
from tests.planning_fixtures import _design_seed
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import _drain, _outcome, _split
from tests.source_file_split_fixtures import splitting as splitting
from tests.test_source_file_batches import _ingest as _ingest_batch
from tests.test_source_file_batches import _plan
from tests.unit_resolution_support import create_run, keyed
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _plain_upload,
    _preview,
    _previewed,
    _promote,
    _promoted,
    _staged,
)
from tests.upload_fixtures import previewing as previewing
from tests.workbook_fixtures import DATETIME, Cell, one_sheet, sheet_profile

pytestmark = pytest.mark.integration
HEADER = ["Timestamp", "Temperature (°C)"]
LAYOUT = sheet_profile(HEADER, [timestamp(), value()])


def _at(micros):
    return datetime.fromisoformat("2026-01-08T10:15").replace(microsecond=micros)


def test_excel_dates_1_001333_seconds_apart_preview_and_store_1_002_seconds_apart(
    client, previewing
):
    data = one_sheet(
        [
            HEADER,
            [Cell(46030.427084762225, DATETIME), 20.25],
            [Cell(46030.42709635173, DATETIME), 21.25],
        ]
    )
    staged = _staged(client, previewing, "readings.xlsx", data)
    preview = _previewed(client, previewing, staged, LAYOUT, "UTC")
    job_id = _promoted(client, previewing, staged, LAYOUT, "UTC", create_run("Temperature"))
    _ingest()
    result = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()["result"]

    assert preview["accounting"]["excel_time_rows"] is None
    assert result["excel_time_rows"] is None
    (series,) = preview["series"]
    assert [series[end]["ts_utc"] for end in ("first", "last")] == [
        "2026-01-08T10:15:00.123000Z",
        "2026-01-08T10:15:01.125000Z",
    ]
    with Session(engine) as db:
        records = db.scalars(
            select(MeasurementRaw)
            .where(MeasurementRaw.job_id == UUID(job_id))
            .order_by(MeasurementRaw.row_index)
        ).all()
        assert [row.time_raw for row in records] == [
            "2026-01-08T10:15:00.123000",
            "2026-01-08T10:15:01.125000",
        ]
        hours = records[1].time_hours
        assert hours is not None and hours * 3600 == pytest.approx(1.002)


def test_rounding_refuses_the_same_two_rows_in_preview_and_ingestion(client, previewing):
    data = one_sheet([HEADER, [_at(100), 20], [_at(200), 21]], top=5, left=1)
    staged = _staged(client, previewing, "collision.xlsx", data)
    refusal = _previewed(client, previewing, staged, LAYOUT, "UTC")["refusal"]
    job_id = _promoted(client, previewing, staged, LAYOUT, "UTC", create_run("Collision"))
    _ingest(refusal="second reading")
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()

    assert job["error_code"] == refusal["code"] == "duplicate_timestamp"
    assert (
        job["safe_error_message"]
        == refusal["message"]
        == (
            "The Excel timestamps in rows 7 and 8 are less than 1 millisecond apart. "
            "They round to the same time for 'Temperature (°C)'. "
            "Export the timestamps as CSV or ISO-8601 text to keep the difference."
        )
    )


@pytest.mark.parametrize("samples", [False, True])
def test_the_job_reports_close_dates_even_past_the_preview_limit(
    client, previewing, monkeypatch, samples
):
    header = [*HEADER, "Sample"] if samples else HEADER
    layout = (
        sheet_profile(
            header,
            [timestamp(), analyte("temperature"), SAMPLE_CODE],
            target="samples",
        )
        if samples
        else LAYOUT
    )
    rows = [[_at(0), 20], [_at(10000), 21], [_at(10700), 22]]
    if samples:
        rows = [[*row, f"S{index}"] for index, row in enumerate(rows)]
    staged = _staged(client, previewing, "close.xlsx", one_sheet([header, *rows]))
    preview = _previewed(client, previewing, staged, layout, "UTC")
    assert preview["accounting"]["excel_time_rows"] == [3, 4]
    monkeypatch.setattr(source_file_preview, "PREVIEW_RECORDS", 2)
    assert _preview(client, previewing, staged, layout, "UTC").status_code == 413
    response = _promote(
        client,
        previewing,
        staged,
        create_run("Close timestamps"),
        layout_profile=canonical_json(layout),
        file_kind="assay" if samples else "timeseries",
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    _ingest()
    job = client.get(f"/api/ingestions/{job_id}", headers=previewing).json()
    assert job["result"]["excel_time_rows"] == [3, 4]


def test_batch_keeps_the_note_on_the_affected_file_and_the_refusal_on_the_collision(
    splitting, monkeypatch
):
    client, engine = splitting
    files = [
        _staged(client, {}, name, one_sheet([HEADER, [_at(0), 20], [_at(gap), 21]]))
        for name, gap in (("normal.xlsx", 10000), ("close.xlsx", 700), ("collision.xlsx", 100))
    ]
    _, revision = _approved_revision(client, {}, files[0], LAYOUT.model_dump(mode="json"))
    monkeypatch.setattr(source_file_preview, "PREVIEW_RECORDS", 1)
    assert _preview(client, {}, files[1], LAYOUT, "UTC").status_code == 413
    experiment, _, units = _design_seed(client)
    etag = client.get(f"/api/experiments/{experiment}").headers["ETag"]
    unit = {"experiment_id": experiment, "unit_id": units[0]["id"]}
    rows = [
        {"source_file_id": files[0], "new_run_name": "Normal", "timezone": "UTC"},
        {"source_file_id": files[1], "destination": unit, "timezone": "UTC"},
        {"source_file_id": files[2], "new_run_name": "Collision", "timezone": "UTC"},
    ]
    plan = _plan(client, revision, rows, etags={experiment: etag})
    assert plan.status_code == 201, plan.text
    batch_id = plan.json()["result"]["id"]
    _ingest_batch(client, batch_id)
    _drain(engine, 3, refused=1)

    outcome = client.get(f"/api/source-file-batches/{batch_id}").json()
    _, close, collision = outcome["files"]
    assert [(file["status"], file.get("excel_time_rows")) for file in outcome["files"]] == [
        ("ingested", None),
        ("ingested", [2, 3]),
        ("failed", None),
    ]
    assert close["destination"] == unit
    assert collision["reason"]["code"] == "duplicate_timestamp"
    assert "rows 2 and 3 are less than 1 millisecond apart" in collision["reason"]["message"]
    assert "CSV or ISO-8601 text" in collision["reason"]["message"]


def test_split_reports_one_pair_in_file_order_across_successful_series(splitting, monkeypatch):
    client, engine = splitting
    header = ["Timestamp", "Well", "OD 600"]
    layout = sheet_profile(header, [timestamp(), SERIES_KEY, value()])
    data = one_sheet(
        [
            header,
            [_at(0), "A", 0.1],
            [_at(700), "A", 0.2],
            [_at(0), "B", 0.3],
            [_at(700), "B", 0.4],
            [_at(0), "C", 0.5],
            [_at(100), "C", 0.6],
        ]
    )
    staged = _staged(client, {}, "wells.xlsx", data)
    monkeypatch.setattr(source_file_preview, "PREVIEW_RECORDS", 1)
    assert _preview(client, {}, staged, select_series(layout, "A"), "UTC").status_code == 413
    rows = [{"series": label, "new_run_name": f"Well {label}"} for label in ("B", "A", "C")]
    split = _split(client, staged, rows, layout={"layout_profile": layout.model_dump(mode="json")})
    assert split.status_code == 202, split.text
    _drain(engine, 3, refused=1)

    outcome = _outcome(client, split.json()["result"]["id"])
    assert outcome["excel_time_rows"] == [2, 3]
    failed = outcome["series"][2]["failure"]
    assert failed["code"] == "duplicate_timestamp"
    assert "rows 6 and 7 are less than 1 millisecond apart" in failed["message"]
    assert "CSV or ISO-8601 text" in failed["message"]


def test_a_planned_unit_job_exposes_the_workbook_rows_in_its_public_result(splitting):
    client, engine = splitting
    experiment, _, units = _design_seed(client)
    etag = client.get(f"/api/experiments/{experiment}").headers["ETag"]
    unit = {"experiment_id": experiment, "unit_id": units[0]["id"]}
    queued = _plain_upload(
        client,
        headers=keyed({"If-Match": etag}),
        content=one_sheet([HEADER, [_at(0), 20], [_at(700), 21]]),
        filename="planned.xlsx",
        destination=json.dumps(unit),
        layout_profile=canonical_json(LAYOUT),
    )
    assert queued.status_code == 202, queued.text
    _drain(engine, 1)

    job = client.get(f"/api/ingestions/{queued.json()['job_id']}").json()
    assert job["result"]["destination"]["unit_id"] == units[0]["id"]
    assert job["result"]["excel_time_rows"] == [2, 3]
