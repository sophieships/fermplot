"""Integration tests for the staged ingestion pipeline.

These tests exercise the full pipeline flow using mocked DB sessions
to verify end-to-end behavior without requiring a live database.
"""

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pandas as pd
import pytest

from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    DataSource,
    IngestionJob,
    Run,
)
from app.services.ingestion_pipeline import IngestionPipeline


def _write_csv(df: pd.DataFrame) -> str:
    tmpdir = tempfile.mkdtemp()
    p = Path(tmpdir) / "test.csv"
    df.to_csv(p, index=False)
    return str(p)


class TestFullPipelineFlow:
    """Test the complete pipeline from run() through all 5 steps."""

    def test_run_creates_job_and_completes(self):
        """run() should create an IngestionJob that ends in completed status."""
        ds_id = uuid4()
        run_id = uuid4()

        ds = DataSource(
            id=ds_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            source_type="csv_upload",
            source_name="test.csv",
            checksum="unique_checksum_123",
            ingested_at=datetime.now(timezone.utc),
        )

        # Track added objects
        added_objects = []

        db = MagicMock()
        db.get.side_effect = lambda model, id_: {
            DataSource: ds,
            Run: Run(
                id=run_id,
                workspace_id=LEGACY_QUARANTINE_ID,
                name="Pipeline run",
            ),
        }.get(model)

        # No existing completed job
        db.query.return_value.filter.return_value.first.return_value = None

        def track_add(obj):
            added_objects.append(obj)

        db.add.side_effect = track_add

        df = pd.DataFrame({"Time (h)": [0.0, 1.0], "OD 600": [0.1, 0.5]})
        file_path = _write_csv(df)

        pipeline = IngestionPipeline(db)

        # We need to patch the normalize step since it requires real DB queries
        with (
            patch.object(pipeline, "_step_normalize"),
            patch.object(pipeline, "_step_validate"),
            patch.object(pipeline, "_step_curate"),
        ):
            job = pipeline.run(
                file_path=file_path,
                data_source_id=str(ds_id),
                run_id=str(run_id),
                timezone="UTC",
                actor="test_user",
            )

        assert job.status == "completed"
        assert job.completed_at is not None
        assert job.started_at is not None

    def test_run_returns_existing_on_duplicate(self):
        """run() should return existing completed job for same data source."""
        ds_id = uuid4()
        existing_job = IngestionJob(
            id=uuid4(),
            data_source_id=ds_id,
            status="completed",
        )

        run_id = uuid4()
        ds = DataSource(
            id=ds_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            source_type="csv_upload",
            checksum="same_checksum",
        )

        db = MagicMock()
        db.get.side_effect = lambda model, id_: {
            DataSource: ds,
            Run: Run(
                id=run_id,
                workspace_id=LEGACY_QUARANTINE_ID,
                name="Duplicate run",
            ),
        }.get(model)
        db.query.return_value.filter.return_value.first.return_value = existing_job

        pipeline = IngestionPipeline(db)
        result = pipeline.run(
            file_path="/some/path.csv",
            data_source_id=str(ds_id),
            run_id=str(run_id),
            timezone="UTC",
            actor="test",
        )

        assert result.id == existing_job.id
        assert result.status == "completed"
        # Should not have created a new job
        db.add.assert_not_called()

    def test_run_marks_failed_on_error(self):
        """run() should mark job as failed when a step raises."""
        ds_id = uuid4()
        run_id = uuid4()
        ds = DataSource(
            id=ds_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            source_type="csv_upload",
            checksum="unique_fail_test",
        )

        db = MagicMock()
        db.get.side_effect = lambda model, id_: {
            DataSource: ds,
            Run: Run(
                id=run_id,
                workspace_id=LEGACY_QUARANTINE_ID,
                name="Failure run",
            ),
        }.get(model)
        db.query.return_value.filter.return_value.first.return_value = None

        pipeline = IngestionPipeline(db)

        # Intake will fail because the file doesn't exist
        with pytest.raises(FileNotFoundError):
            pipeline.run(
                file_path="/nonexistent/file.csv",
                data_source_id=str(ds_id),
                run_id=str(run_id),
                timezone="UTC",
                actor="test",
            )

        # Find the job that was added
        added_jobs = [
            call[0][0] for call in db.add.call_args_list if isinstance(call[0][0], IngestionJob)
        ]
        assert len(added_jobs) == 1
        assert added_jobs[0].status == "failed"

    def test_run_raises_for_missing_data_source(self):
        """run() should raise ValueError for nonexistent data source."""
        db = MagicMock()
        db.get.return_value = None

        pipeline = IngestionPipeline(db)
        with pytest.raises(ValueError, match="not found"):
            pipeline.run(
                file_path="/some/path.csv",
                data_source_id=str(uuid4()),
                run_id=str(uuid4()),
                timezone="UTC",
                actor="test",
            )


class TestParseToRawIntegration:
    """Test parse_to_raw via the pipeline's parse step."""

    def test_parse_produces_expected_raw_fields(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

        df = pd.DataFrame(
            {
                "Time (h)": [0.0, 1.0, 2.0],
                "Temperature (°C)": [25.0, 26.5, 27.0],
            }
        )
        file_path = _write_csv(df)

        batches: list[list] = []
        with patch(
            "app.services.ingestion_pipeline.insert_models_in_batches",
            side_effect=lambda _db, rows: batches.append(list(rows)),
        ):
            pipeline._step_parse(job, file_path, str(uuid4()))

        # Verify 3 MeasurementRaw rows were sent to the bulk seam as one batch.
        assert len(batches) == 1
        assert len(batches[0]) == 3

        # Check the first inserted raw record.
        first_raw = batches[0][0]
        assert first_raw.column_name == "Temperature (°C)"
        assert first_raw.unit_raw == "°C"
        assert first_raw.value_numeric is not None


class TestParseCsvProcessorMethod:
    """Test parse_to_raw on CSVProcessor directly."""

    def test_parse_to_raw_basic(self):
        from app.core.csv_processor import CSVProcessor

        df = pd.DataFrame(
            {
                "Time (h)": [0.0, 1.0],
                "pH": [7.0, 6.8],
            }
        )
        file_path = _write_csv(df)

        processor = CSVProcessor(db=None, require_db=False)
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

    def test_parse_to_raw_multiple_time_groups(self):
        from app.core.csv_processor import CSVProcessor

        df = pd.DataFrame(
            {
                "Time (h)": [0.0, 1.0],
                "OD 600": [0.1, 0.5],
                "Time (h).1": [0.0, 0.5],
                "DO (%)": [100.0, 99.0],
            }
        )
        # Rename to simulate duplicate headers
        df.columns = ["Time (h)", "OD 600", "Time (h)", "DO (%)"]
        file_path = _write_csv(df)

        processor = CSVProcessor(db=None, require_db=False)
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        # 2 OD rows + 2 DO rows = 4
        assert len(result["raw_records"]) == 4

        columns = {r["column_name"] for r in result["raw_records"]}
        assert "OD 600" in columns
        assert "DO (%)" in columns

    def test_parse_to_raw_timestamp_columns(self):
        from app.core.csv_processor import CSVProcessor

        df = pd.DataFrame(
            {
                "Timestamp": [
                    "2025-01-01T08:00:00Z",
                    "2025-01-01T10:00:00Z",
                ],
                "Glucose (g/L)": [10.0, 8.5],
            }
        )
        file_path = _write_csv(df)

        processor = CSVProcessor(db=None, require_db=False)
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        assert len(result["raw_records"]) == 2

        # Check hours conversion (2 hours apart)
        hours = sorted(r["time_hours"] for r in result["raw_records"])
        assert hours == [0.0, 2.0]

    def test_parse_to_raw_no_time_columns(self):
        from app.core.csv_processor import CSVProcessor

        df = pd.DataFrame({"A": [1, 2], "B": [3, 4]})
        file_path = _write_csv(df)

        processor = CSVProcessor(db=None, require_db=False)
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        assert result["raw_records"] == []
