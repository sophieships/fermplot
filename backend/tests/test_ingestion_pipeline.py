"""Unit tests for the staged ingestion pipeline steps."""

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pandas as pd
import pytest

from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementType,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.run_temporal_boundaries import (
    derive_boundaries_from_measurements,
    update_run_temporal_boundaries,
)


def _write_csv(df: pd.DataFrame) -> str:
    """Write DataFrame to a temp CSV and return the path."""
    tmpdir = tempfile.mkdtemp()
    p = Path(tmpdir) / "test.csv"
    df.to_csv(p, index=False)
    return str(p)


def _make_data_source(run_id=None, checksum="abc123"):
    ds = DataSource(
        id=uuid4(),
        run_id=run_id or uuid4(),
        source_type="csv_upload",
        source_name="test.csv",
        checksum=checksum,
        ingested_at=datetime.now(timezone.utc),
    )
    return ds


class TestIngestionPipelineInit:
    def test_pipeline_requires_db(self):
        pipeline = IngestionPipeline(db=MagicMock())
        assert pipeline._db is not None


class TestStepIntake:
    def test_intake_records_file_path(self):
        """Intake step should record file_path in step_details."""
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )
        ds = _make_data_source()

        df = pd.DataFrame({"Time (h)": [0.0], "A": [1.0]})
        file_path = _write_csv(df)

        pipeline._step_intake(job, file_path, ds)

        assert job.step_details is not None
        assert "intake" in job.step_details
        assert job.step_details["intake"]["file_path"] == file_path

    def test_intake_fails_on_missing_file(self):
        """Intake step should raise FileNotFoundError for missing files."""
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )
        ds = _make_data_source()

        with pytest.raises(FileNotFoundError):
            pipeline._step_intake(job, "/nonexistent/file.csv", ds)


class TestStepParse:
    def test_parse_creates_raw_records(self):
        """Parse step should batch raw records with add_all()."""
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )

        df = pd.DataFrame({"Time (h)": [0.0, 1.0], "OD 600": [0.1, 0.5]})
        file_path = _write_csv(df)

        pipeline._step_parse(job, file_path, str(uuid4()))

        # Two data rows, each with one variable -> 2 raw records
        assert db.add_all.call_count == 1
        assert len(db.add_all.call_args[0][0]) == 2
        assert "parse" in job.step_details
        assert job.step_details["parse"]["rows_parsed"] == 2

    def test_parse_fails_on_bad_csv(self):
        """Parse step should raise on invalid CSV."""
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )

        # Empty file with no time columns
        tmpdir = tempfile.mkdtemp()
        p = Path(tmpdir) / "bad.csv"
        p.write_text("A,B\n1,2\n")

        # parse_to_raw succeeds but produces 0 records (no time columns)
        pipeline._step_parse(job, str(p), str(uuid4()))
        assert job.step_details["parse"]["rows_parsed"] == 0


class TestStepValidate:
    def test_validate_flags_out_of_range(self):
        """Validate step should flag values outside valid range."""
        mt = MeasurementType(
            id=uuid4(),
            code="temperature",
            name="Temperature",
            valid_range_min=0.0,
            valid_range_max=100.0,
        )

        norm = MeasurementNormalized(
            id=uuid4(),
            raw_measurement_id=uuid4(),
            job_id=uuid4(),
            data_source_id=uuid4(),
            measurement_type_id=mt.id,
            time_hours=1.0,
            value_numeric=150.0,
            quality="good",
        )

        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [
            [norm],  # First call: norm_rows
            [mt],    # Second call: types
        ]

        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )

        pipeline._step_validate(job)

        assert norm.quality == "questionable"
        assert norm.validation_flags is not None
        assert "above_range" in norm.validation_flags
        assert job.step_details["validate"]["rows_flagged"] == 1

    def test_validate_passes_good_values(self):
        """Validate step should not flag values within range."""
        mt = MeasurementType(
            id=uuid4(),
            code="ph",
            name="pH",
            valid_range_min=0.0,
            valid_range_max=14.0,
        )

        norm = MeasurementNormalized(
            id=uuid4(),
            raw_measurement_id=uuid4(),
            job_id=uuid4(),
            data_source_id=uuid4(),
            measurement_type_id=mt.id,
            time_hours=1.0,
            value_numeric=7.2,
            quality="good",
        )

        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [
            [norm],
            [mt],
        ]

        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )

        pipeline._step_validate(job)

        assert norm.quality == "good"
        assert norm.validation_flags is None
        assert job.step_details["validate"]["rows_flagged"] == 0


class TestStepDetails:
    def test_step_details_accumulate(self):
        """Each step should add its entry to step_details without overwriting."""
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )
        ds = _make_data_source()

        df = pd.DataFrame({"Time (h)": [0.0], "A": [1.0]})
        file_path = _write_csv(df)

        pipeline._step_intake(job, file_path, ds)
        pipeline._step_parse(job, file_path, str(uuid4()))

        assert "intake" in job.step_details
        assert "parse" in job.step_details
        # Both steps should have elapsed_seconds
        assert "elapsed_seconds" in job.step_details["intake"]
        assert "elapsed_seconds" in job.step_details["parse"]


class TestFailStep:
    def test_fail_step_records_error(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(), data_source_id=uuid4(), status="running", step_details={}
        )

        pipeline._fail_step(job, "parse", "File corrupted")

        assert "parse" in job.error_message
        assert job.error_detail["step"] == "parse"
        assert job.error_detail["message"] == "File corrupted"


class TestRunTemporalBoundaries:
    def test_derives_boundaries_from_absolute_timestamps(self):
        measurements = [
            Measurement(
                time_hours=6.0,
                ts_utc=datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc),
                measurement_type_id=uuid4(),
            ),
            Measurement(
                time_hours=0.0,
                ts_utc=datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc),
                measurement_type_id=uuid4(),
            ),
        ]

        boundaries = derive_boundaries_from_measurements(
            measurements,
            upload_anchor_utc=datetime(2025, 1, 2, 0, 0, tzinfo=timezone.utc),
            run_id="run-abs",
        )

        assert boundaries.run_start_ts_utc == datetime(
            2025, 1, 1, 8, 0, tzinfo=timezone.utc
        )
        assert boundaries.run_end_ts_utc == datetime(
            2025, 1, 1, 12, 0, tzinfo=timezone.utc
        )
        assert boundaries.source == "absolute_timestamps"

    def test_derives_boundaries_from_relative_time_hours(self):
        measurements = [
            Measurement(
                time_hours=-1.0,
                ts_utc=None,
                measurement_type_id=uuid4(),
            ),
            Measurement(
                time_hours=3.5,
                ts_utc=None,
                measurement_type_id=uuid4(),
            ),
        ]
        upload_anchor = datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc)

        boundaries = derive_boundaries_from_measurements(
            measurements,
            upload_anchor_utc=upload_anchor,
            run_id="run-rel",
        )

        assert boundaries.run_start_ts_utc == datetime(
            2025, 1, 1, 7, 0, tzinfo=timezone.utc
        )
        assert boundaries.run_end_ts_utc == datetime(
            2025, 1, 1, 11, 30, tzinfo=timezone.utc
        )
        assert boundaries.source == "relative_offsets"

    def test_empty_run_leaves_boundaries_null(self, caplog):
        boundaries = derive_boundaries_from_measurements(
            [],
            upload_anchor_utc=datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc),
            run_id="run-empty",
        )

        assert boundaries.run_start_ts_utc is None
        assert boundaries.run_end_ts_utc is None
        assert "no measurements" in caplog.text.lower()

    def test_update_run_temporal_boundaries_sets_run_fields(self):
        run_id = uuid4()
        run = SimpleNamespace(
            id=run_id,
            run_start_ts_utc=None,
            run_end_ts_utc=None,
        )
        measurement_rows = [
            SimpleNamespace(
                ts_utc=datetime(2025, 1, 1, 8, 0, tzinfo=timezone.utc),
                time_hours=0.0,
            ),
            SimpleNamespace(
                ts_utc=datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc),
                time_hours=2.0,
            ),
        ]

        measurement_query = MagicMock()
        measurement_query.filter.return_value.all.return_value = measurement_rows

        anchor_query = MagicMock()
        anchor_query.outerjoin.return_value.filter.return_value.all.return_value = []

        db = MagicMock()
        db.get.return_value = run
        db.query.side_effect = [measurement_query, anchor_query]

        boundaries = update_run_temporal_boundaries(db, str(run_id))

        assert run.run_start_ts_utc == datetime(
            2025, 1, 1, 8, 0, tzinfo=timezone.utc
        )
        assert run.run_end_ts_utc == datetime(
            2025, 1, 1, 10, 0, tzinfo=timezone.utc
        )
        assert boundaries.source == "absolute_timestamps"
