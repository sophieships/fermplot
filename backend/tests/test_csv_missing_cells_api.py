"""A time-series upload stores only numbers and refuses a file with a cell it cannot read."""

import pytest

from app.db.database import SessionLocal
from app.models.domain import DataSource, MeasurementChannel
from app.services.ingestion_pipeline import CodedIngestionInputError
from app.workers.ingestion import IngestionWorker
from tests.unit_resolution_support import create_run, ingest, prepare_ingest_env, upload

pytestmark = pytest.mark.integration

MISSING = ["NaN", "NA", "N/A", "", "null"]


def _stored(run_id):
    with SessionLocal() as db:
        channels = (
            db.query(MeasurementChannel)
            .join(DataSource, MeasurementChannel.data_source_id == DataSource.id)
            .filter(DataSource.run_id == run_id)
            .all()
        )
        return [value for channel in channels for value in channel.value]


def test_upload_stores_only_the_number_and_reads_missing_markers_as_absent(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("missing cells")
    rows = "".join(f"{hour},{cell}\n" for hour, cell in enumerate(["1.0", *MISSING]))

    detail = ingest(client, auth, "missing-cells.csv", f"Time (h),od600\n{rows}", run_id)

    assert detail["status"] == "completed"
    assert detail["step_details"]["parse"]["rows_parsed"] == 1
    assert _stored(run_id) == [1.0]


def test_upload_refuses_a_file_with_text_in_a_value_column_and_names_the_cell(
    requires_postgres, client, monkeypatch, tmp_path
):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    run_id = create_run("text cell")
    response = upload(
        client, auth, "text-cell.csv", "Time (h),od600\n0,1.0\n1,<0.5\n2,1.2\n", run_id
    )
    assert response.status_code == 202, response.text

    with SessionLocal() as db, pytest.raises(CodedIngestionInputError):
        IngestionWorker(db, heartbeat_session_factory=None).run_once()
    detail = client.get(
        f"/api/ingestions/{response.json()['job_id']}", headers={"Authorization": auth}
    ).json()

    assert detail["status"] == "dead_letter"
    assert detail["error_code"] == "value_not_numeric"
    assert detail["safe_error_message"] == "Row 3, column 'od600': '<0.5' is not a number."
    assert _stored(run_id) == []
