"""Integration tests for the staged ingestion pipeline on mocked DB sessions."""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pandas as pd
import pytest

from app.core.digests import sha256_hex
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    DataSource,
    IngestionJob,
    Run,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.run_temporal_boundaries import RunTimeFramePublication


class TestFullPipelineFlow:
    """Test the complete pipeline from run() through all 5 steps."""

    def test_run_creates_job_and_completes(self, write_csv):
        ds_id = uuid4()
        run_id = uuid4()

        ds = DataSource(
            id=ds_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            source_type="csv_upload",
            source_kind="timeseries",
            source_name="test.csv",
            checksum="unique_checksum_123",
            ingested_at=datetime.now(timezone.utc),
        )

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

        db.query.return_value.filter.return_value.first.return_value = None
        db.scalar.return_value = None

        def track_add(obj):
            added_objects.append(obj)

        db.add.side_effect = track_add

        df = pd.DataFrame({"Time (h)": [0.0, 1.0], "OD 600": [0.1, 0.5]})
        file_path = write_csv(df)
        ds.checksum = sha256_hex(Path(file_path).read_bytes())

        pipeline = IngestionPipeline(db)

        with (
            patch.object(pipeline, "_step_normalize"),
            patch.object(pipeline, "_step_validate"),
            patch.object(pipeline, "_step_curate"),
            patch(
                "app.services.ingestion_pipeline.database_now",
                return_value=datetime.now(timezone.utc),
            ),
            # The time frame reads measurements this double does not hold.
            patch(
                "app.services.ingestion_pipeline.publish_run_time_frame",
                return_value=RunTimeFramePublication(None, False, 0, 0),
            ),
        ):
            job = pipeline.run(
                file_path=file_path,
                data_source_id=str(ds_id),
                run_id=str(run_id),
                timezone="UTC",
                actor="test_user",
                workspace_id=LEGACY_QUARANTINE_ID,
            )

        assert job.status == "completed"
        assert job.completed_at is not None
        assert job.started_at is not None

    def test_run_returns_existing_on_duplicate(self):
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
            source_kind="timeseries",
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
            workspace_id=LEGACY_QUARANTINE_ID,
        )

        assert result.id == existing_job.id
        assert result.status == "completed"
        db.add.assert_not_called()

    def test_run_marks_failed_on_error(self):
        ds_id = uuid4()
        run_id = uuid4()
        ds = DataSource(
            id=ds_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            source_type="csv_upload",
            source_kind="timeseries",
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
        db.scalar.return_value = None

        pipeline = IngestionPipeline(db)

        with pytest.raises(FileNotFoundError):
            pipeline.run(
                file_path="/nonexistent/file.csv",
                data_source_id=str(ds_id),
                run_id=str(run_id),
                timezone="UTC",
                actor="test",
                workspace_id=LEGACY_QUARANTINE_ID,
            )

        added_jobs = [
            call[0][0] for call in db.add.call_args_list if isinstance(call[0][0], IngestionJob)
        ]
        assert len(added_jobs) == 1
        assert added_jobs[0].status == "failed"

    def test_run_raises_for_missing_data_source(self):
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

    def test_parse_produces_expected_raw_fields(self, write_csv):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        source = DataSource(id=uuid4(), workspace_id=LEGACY_QUARANTINE_ID, run_id=uuid4(),
                            source_type="csv_upload", source_kind="timeseries")
        db.get.side_effect = lambda model, id_: {DataSource: source, Run: Run(id=source.run_id, workspace_id=source.workspace_id, name="Parse run")}.get(model)
        db.scalar.return_value = None
        job = IngestionJob(id=uuid4(), data_source_id=source.id, status="running", step_details={})

        df = pd.DataFrame(
            {
                "Time (h)": [0.0, 1.0, 2.0],
                "Temperature (°C)": [25.0, 26.5, 27.0],
            }
        )
        file_path = write_csv(df)

        batches: list[list] = []
        with patch(
            "app.services.ingestion_pipeline.insert_models_in_batches",
            side_effect=lambda _db, rows: batches.append(list(rows)),
        ):
            pipeline._step_parse(job, file_path, str(source.id))

        assert len(batches) == 1
        assert len(batches[0]) == 3

        first_raw = batches[0][0]
        assert first_raw.column_name == "Temperature (°C)"
        assert first_raw.unit_raw == "°C"
        assert first_raw.value_numeric is not None


class TestParseCsvProcessorMethod:
    """Test parse_to_raw on CSVProcessor directly."""

    def test_parse_to_raw_basic(self, write_csv):
        from app.core.csv_processor import CSVProcessor

        df = pd.DataFrame(
            {
                "Time (h)": [0.0, 1.0],
                "pH": [7.0, 6.8],
            }
        )
        file_path = write_csv(df)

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

    def test_parse_to_raw_multiple_time_groups(self, write_csv):
        from app.core.csv_processor import CSVProcessor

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

        processor = CSVProcessor(db=None, require_db=False)
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        assert len(result["raw_records"]) == 4

        columns = {r["column_name"] for r in result["raw_records"]}
        assert "OD 600" in columns
        assert "DO (%)" in columns

    def test_parse_to_raw_timestamp_columns(self, write_csv):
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
        file_path = write_csv(df)

        processor = CSVProcessor(db=None, require_db=False)
        result = processor.parse_to_raw(file_path)

        assert result["success"] is True
        assert len(result["raw_records"]) == 2

        hours = sorted(r["time_hours"] for r in result["raw_records"])
        assert hours == [0.0, 2.0]

    def test_parse_to_raw_no_time_columns(self, write_csv):
        from app.core.csv_processor import CSVProcessor

        df = pd.DataFrame({"A": [1, 2], "B": [3, 4]})
        file_path = write_csv(df)

        processor = CSVProcessor(db=None, require_db=False)
        result = processor.parse_to_raw(file_path)

        assert result["success"] is False
        assert result["error_code"] == "csv_time_column_missing"
        assert result["raw_records"] == []
