"""A time-series upload counts every value cell it does not store (#1344)."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import DataSource, MeasurementRaw
from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env

pytestmark = [pytest.mark.core, pytest.mark.integration]

UNSTORED = ["NaN", "NA", "N/A", "abc", "1_000", "<0.5", "", "null"]


def test_upload_reports_each_unstored_cell_and_stores_only_the_number(
    requires_postgres, client, monkeypatch, tmp_path
):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("missing cells")
    rows = "".join(f"{hour},{cell}\n" for hour, cell in enumerate(["1.0", *UNSTORED]))

    detail = ingest(client, api_key, "missing-cells.csv", f"Time (h),od600\n{rows}", run_id)

    assert detail["status"] == "completed"
    parse = detail["step_details"]["parse"]
    assert parse["skipped_non_numeric"] == len(UNSTORED)
    assert [(entry["value"], entry["reason"]) for entry in parse["skipped_values"]] == [
        ("NaN", "missing"),
        ("NA", "missing"),
        ("N/A", "missing"),
        ("abc", "not_numeric"),
        ("1_000", "not_numeric"),
        ("<0.5", "not_numeric"),
        ("", "missing"),
        ("null", "missing"),
    ]
    with SessionLocal() as db:
        stored = (
            db.query(MeasurementRaw.value_raw, MeasurementRaw.value_numeric)
            .join(DataSource, MeasurementRaw.data_source_id == DataSource.id)
            .filter(DataSource.run_id == run_id)
            .all()
        )
    assert stored == [("1.0", 1.0)]
