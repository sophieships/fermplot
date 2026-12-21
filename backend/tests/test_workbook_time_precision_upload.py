from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.layout_profile import canonical_json
from app.db.database import engine
from app.models.domain import MeasurementRaw
from app.services import source_file_preview
from tests.layout_profile_fixtures import SAMPLE_CODE, analyte, timestamp, value
from tests.unit_resolution_support import create_run
from tests.upload_fixtures import _ingest, _preview, _previewed, _promote, _promoted, _staged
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
