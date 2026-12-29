"""Whole pipeline runs on stored sources, and the raw records the CSV parser hands them."""

from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest
from sqlalchemy import select

from app.core.csv_processor import CSVProcessor
from app.core.digests import sha256_hex
from app.db.database import SessionLocal
from app.models.domain import IngestionJob
from app.services.ingestion_pipeline import IngestionPipeline
from tests.ingestion_job_fixtures import stored_source as stored_source


def _run_pipeline(db, source, file_path):
    return IngestionPipeline(db).run(
        file_path=str(file_path),
        data_source_id=str(source.id),
        run_id=str(source.run_id),
        timezone="UTC",
        actor="test",
        workspace_id=source.workspace_id,
    )


@pytest.mark.integration
def test_a_source_ingests_once_and_a_repeat_returns_the_completed_job(stored_source, write_csv):
    db, source, queued = stored_source
    db.delete(queued)
    db.commit()
    path = write_csv(pd.DataFrame({"Time (h)": [0.0, 1.0], "OD 600": [0.1, 0.5]}))
    source.checksum = sha256_hex(Path(path).read_bytes())
    db.commit()

    first = _run_pipeline(db, source, path)
    db.commit()
    repeated = _run_pipeline(db, source, "/some/path.csv")

    assert (first.status, first.error_message) == ("completed", None)
    assert first.started_at is not None and first.completed_at is not None
    assert repeated.id == first.id
    jobs = select(IngestionJob.id).where(IngestionJob.data_source_id == source.id)
    assert db.scalars(jobs).all() == [first.id]


@pytest.mark.integration
def test_a_missing_file_fails_the_stored_job(stored_source):
    db, source, queued = stored_source
    db.delete(queued)
    db.commit()

    with pytest.raises(FileNotFoundError):
        _run_pipeline(db, source, "/nonexistent/file.csv")
    db.commit()

    job = db.scalars(select(IngestionJob).where(IngestionJob.data_source_id == source.id)).one()
    assert (job.status, job.error_detail["code"]) == ("failed", "source_file_missing")


@pytest.mark.integration
def test_an_unknown_source_is_refused(requires_postgres):
    with SessionLocal() as db, pytest.raises(ValueError, match="not found"):
        IngestionPipeline(db).run(
            file_path="/some/path.csv",
            data_source_id=str(uuid4()),
            run_id=str(uuid4()),
            timezone="UTC",
            actor="test",
        )


class TestParseCsvProcessorMethod:
    """Test parse_to_raw on CSVProcessor directly."""

    def test_parse_to_raw_basic(self, write_csv):
        df = pd.DataFrame(
            {
                "Time (h)": [0.0, 1.0],
                "pH": [7.0, 6.8],
            }
        )
        file_path = write_csv(df)

        processor = CSVProcessor()
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        assert len(result["raw_records"]) == 2
        assert result["metadata"]["variables"] == [
            {
                "column_name": "pH",
                "unit": None,
                "point_count": 2,
                "time_range": [0.0, 1.0],
            }
        ]

        rec = result["raw_records"][0]
        assert rec["column_name"] == "pH"
        assert rec["value_numeric"] in [7.0, 6.8]
        assert "time_hours" in rec
        assert "row_index" in rec

    def test_parse_to_raw_multiple_time_groups(self, write_csv):
        df = pd.DataFrame(
            {
                "Time (h)": [0.0, 1.0],
                "OD 600": [0.1, 0.5],
                "Time (h).1": [0.0, 0.5],
                "DO (%)": [100.0, 99.0],
            }
        )
        df.columns = ["Time (h)", "OD 600", "Time (h)", "DO (%)"]
        file_path = write_csv(df)

        processor = CSVProcessor()
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        assert len(result["raw_records"]) == 4

        columns = {r["column_name"] for r in result["raw_records"]}
        assert "OD 600" in columns
        assert "DO (%)" in columns

    def test_parse_to_raw_timestamp_columns(self, write_csv):
        df = pd.DataFrame(
            {
                "Timestamp": [
                    "2025-01-01T08:00:00Z",
                    "2025-01-01T10:00:00Z",
                ],
                "Glucose (g/L)": [10.0, 8.5],
            }
        )
        file_path = write_csv(df)

        processor = CSVProcessor()
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        assert len(result["raw_records"]) == 2

        hours = sorted(r["time_hours"] for r in result["raw_records"])
        assert hours == [0.0, 2.0]
