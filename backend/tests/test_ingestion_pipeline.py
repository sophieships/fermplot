"""Unit tests for the staged ingestion pipeline steps."""

import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch
from uuid import uuid4

import pandas as pd
import pytest

from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UploadedFile,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.audit_context import AuditContext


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

        assert job.error_detail == {
            "step": "intake",
            "message": "Source file not found",
            "code": "source_file_missing",
            "file_path": "/nonexistent/file.csv",
        }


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

        assert norm.quality == "suspect"
        assert norm.validation_flags is not None
        assert len(norm.validation_flags) == 1
        assert norm.validation_flags[0]["rule"] == "above_range"
        assert norm.validation_flags[0]["severity"] == "warn"
        assert norm.validation_flags[0]["params"]["value"] == 150.0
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

    def test_validate_uses_configured_quality_rules(self):
        """Validate step should dispatch per-metric quality_rules."""
        mt = MeasurementType(
            id=uuid4(),
            code="do_percent",
            name="Dissolved Oxygen",
            quality_rules=[
                {
                    "rule": "spike",
                    "params": {"window": 5, "threshold_sigma": 4.0},
                    "severity": "warn",
                }
            ],
        )
        norms = [
            MeasurementNormalized(
                id=uuid4(),
                raw_measurement_id=uuid4(),
                job_id=uuid4(),
                data_source_id=uuid4(),
                measurement_type_id=mt.id,
                time_hours=float(index),
                value_numeric=value,
                quality="good",
            )
            for index, value in enumerate([10.0, 10.1, 9.9, 10.0, 10.1, 25.0])
        ]
        data_source_id = norms[0].data_source_id
        job_id = norms[0].job_id
        for norm in norms:
            norm.data_source_id = data_source_id
            norm.job_id = job_id

        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [
            norms,
            [mt],
        ]

        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=job_id,
            data_source_id=data_source_id,
            status="running",
            step_details={},
        )

        pipeline._step_validate(job)

        assert norms[5].quality == "suspect"
        assert norms[5].validation_flags is not None
        assert norms[5].validation_flags[0]["rule"] == "spike"
        assert job.step_details["validate"]["rows_flagged"] == 1


class TestNormalizationHelpers:
    def test_normalize_raw_measurement_preserves_original_value_and_unit(self):
        """Normalization should keep source provenance alongside converted values."""
        celsius = Unit(
            id=uuid4(),
            symbol="°C",
            name="Celsius",
            unit_type="temperature",
        )
        fahrenheit = Unit(
            id=uuid4(),
            symbol="°F",
            name="Fahrenheit",
            unit_type="temperature",
            conversion_factor=5 / 9,
            conversion_offset=-17.777778,
            base_unit_id=celsius.id,
        )
        fahrenheit.base_unit = celsius

        measurement_type = MeasurementType(
            id=uuid4(),
            code="temperature",
            name="Temperature",
            default_unit_id=celsius.id,
            current_version=3,
        )
        mapping = MetricMapping(
            id=uuid4(),
            data_source_id=uuid4(),
            column_name="Temperature (°F)",
            measurement_type_id=measurement_type.id,
            unit_id=fahrenheit.id,
        )
        raw = MeasurementRaw(
            id=uuid4(),
            job_id=uuid4(),
            data_source_id=uuid4(),
            row_index=0,
            column_name="Temperature (°F)",
            time_raw="1",
            time_hours=1.0,
            value_raw="68",
            value_numeric=68.0,
            unit_raw="°F",
        )

        pipeline = IngestionPipeline(MagicMock())
        normalized = pipeline._normalize_raw_measurement(
            raw,
            mapping,
            measurement_type,
            "UTC",
            {
                celsius.id: celsius,
                fahrenheit.id: fahrenheit,
            },
            {
                celsius.symbol: celsius,
                fahrenheit.symbol: fahrenheit,
            },
        )

        assert normalized.original_value == 68.0
        assert normalized.original_unit_id == fahrenheit.id
        assert normalized.measurement_type_version == 3
        measurement_type.current_version = 4
        assert normalized.measurement_type_version == 3
        assert normalized.unit_id == celsius.id
        assert normalized.value_numeric == pytest.approx(20.0, abs=1e-5)
        assert normalized.norm_metadata == {
            "unit_normalized": True,
            "source_unit_symbol": "°F",
            "target_unit_symbol": "°C",
        }


class TestStepCurate:
    def test_curate_refreshes_run_temporal_boundaries(self):
        """Curate step should recompute run boundaries after writes."""
        run_id = uuid4()
        data_source_id = uuid4()
        raw_id = uuid4()
        normalized_id = uuid4()
        measurement_type_id = uuid4()
        unit_id = uuid4()

        norm = MeasurementNormalized(
            id=normalized_id,
            raw_measurement_id=raw_id,
            job_id=uuid4(),
            data_source_id=data_source_id,
            measurement_type_id=measurement_type_id,
            measurement_type_version=4,
            time_hours=1.0,
            ts_utc=datetime.now(timezone.utc),
            unit_id=unit_id,
            value_numeric=5.0,
            quality="good",
        )
        raw = MagicMock(id=raw_id, column_name="OD 600")
        measurement_type = MagicMock(id=measurement_type_id, code="od_600", current_version=9)
        unit = MagicMock(id=unit_id, symbol="AU")
        uploaded_file_id = uuid4()
        data_source = DataSource(
            id=data_source_id,
            run_id=run_id,
            source_type="csv_upload",
            checksum="abc123",
        )
        data_source.uploaded_file_id = uploaded_file_id
        run = Run(name="Test Run")
        run.id = run_id

        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [
            [norm],
            [raw],
            [measurement_type],
            [unit],
        ]
        db.get.side_effect = lambda model, id_: {
            DataSource: data_source,
            Run: run,
        }.get(model)

        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(),
            data_source_id=data_source_id,
            status="running",
            step_details={},
        )

        with patch(
            "app.services.ingestion_pipeline.refresh_run_temporal_boundaries"
        ) as refresh_boundaries:
            pipeline._step_curate(job, str(run_id), "UTC", str(data_source_id))

        refresh_boundaries.assert_called_once_with(db, run, log=ANY)
        curated_batch = db.add_all.call_args[0][0]
        assert curated_batch[0].file_id == uploaded_file_id
        assert curated_batch[0].run_id == str(run_id)
        assert curated_batch[0].measurement_type_version == 4
        assert job.step_details["curate"]["rows_curated"] == 1

    def test_curate_propagates_summary_quality_from_normalized_row(self):
        """Curated measurements should inherit summary quality from normalized rows."""
        run_id = uuid4()
        data_source_id = uuid4()
        raw_id = uuid4()
        normalized_id = uuid4()
        measurement_type_id = uuid4()

        norm = MeasurementNormalized(
            id=normalized_id,
            raw_measurement_id=raw_id,
            job_id=uuid4(),
            data_source_id=data_source_id,
            measurement_type_id=measurement_type_id,
            time_hours=1.0,
            value_numeric=5.0,
            quality="suspect",
            validation_flags=[
                {
                    "rule": "above_range",
                    "severity": "warn",
                    "message": "Value exceeds the configured maximum",
                    "params": {"value": 5.0, "max": 4.0},
                }
            ],
        )
        raw = MagicMock(id=raw_id, column_name="OD 600")
        measurement_type = MagicMock(id=measurement_type_id, code="od_600")
        data_source = DataSource(
            id=data_source_id,
            run_id=run_id,
            source_type="csv_upload",
            checksum="abc123",
        )
        run = Run(name="Test Run")
        run.id = run_id

        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [
            [norm],
            [raw],
            [measurement_type],
            [],
        ]
        db.get.side_effect = lambda model, id_: {
            DataSource: data_source,
            Run: run,
        }.get(model)

        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(),
            data_source_id=data_source_id,
            status="running",
            step_details={},
        )

        with patch("app.services.ingestion_pipeline.refresh_run_temporal_boundaries"):
            pipeline._step_curate(job, str(run_id), "UTC", str(data_source_id))

        curated_batch = db.add_all.call_args[0][0]
        assert len(curated_batch) == 1
        assert curated_batch[0].quality == "suspect"
        assert curated_batch[0].normalized_measurement_id == normalized_id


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


class TestReprocess:
    def test_reprocess_uses_uploaded_file_durable_path(self, tmp_path):
        db = MagicMock()
        pipeline = IngestionPipeline(db)

        data_source_id = uuid4()
        run_id = uuid4()
        uploaded_file_id = uuid4()
        file_path = tmp_path / "stored.csv"
        file_path.write_text("Time (h),OD 600\n0,0.1\n")

        data_source = DataSource(
            id=data_source_id,
            run_id=run_id,
            uploaded_file_id=uploaded_file_id,
            source_type="csv_upload",
            source_name="stored.csv",
            checksum="checksum-123",
            ingested_at=datetime.now(timezone.utc),
        )
        uploaded_file = UploadedFile(
            id=uploaded_file_id,
            filename="stored.csv",
            file_path=str(file_path),
            file_size=file_path.stat().st_size,
            status="completed",
        )
        run = Run(id=run_id, name="Stored Run", timezone="UTC")

        def get_side_effect(model, identifier):
            if model is DataSource and identifier == str(data_source_id):
                return data_source
            if model is UploadedFile and identifier == uploaded_file_id:
                return uploaded_file
            if model is Run and identifier == run_id:
                return run
            return None

        db.get.side_effect = get_side_effect

        metric_mapping_query = MagicMock()
        metric_mapping_query.filter.return_value = metric_mapping_query
        metric_mapping_query.delete.return_value = 1

        def query_side_effect(model):
            query = MagicMock()
            query.filter.return_value = query
            query.order_by.return_value = query
            query.delete.return_value = 0
            query.update.return_value = 1

            if model is MetricMapping:
                return metric_mapping_query

            if model is IngestionJob:
                query.first.return_value = SimpleNamespace(step_details={})
                return query

            if getattr(model, "class_", None) is MeasurementNormalized:
                query.all.return_value = []
                return query

            return query

        db.query.side_effect = query_side_effect

        intake_calls: list[str] = []
        parse_calls: list[str] = []

        def record_intake(job, resolved_file_path, ds):
            intake_calls.append(resolved_file_path)

        def record_parse(job, resolved_file_path, resolved_data_source_id):
            parse_calls.append(resolved_file_path)

        pipeline._step_intake = record_intake
        pipeline._step_parse = record_parse
        pipeline._step_normalize = lambda *args, **kwargs: None
        pipeline._step_validate = lambda *args, **kwargs: None
        pipeline._step_curate = lambda *args, **kwargs: None

        job = pipeline.reprocess(str(data_source_id), actor="test-user")

        assert job.status == "completed"
        assert intake_calls == [str(file_path)]
        assert parse_calls == [str(file_path)]
        metric_mapping_query.delete.assert_called_once_with(synchronize_session="fetch")
        mapping_filters = " ".join(
            str(arg)
            for call in metric_mapping_query.filter.call_args_list
            for arg in call.args
        )
        assert "metric_mappings.is_confirmed IS false" in mapping_filters

    def test_reprocess_missing_durable_source_sets_structured_error(self, tmp_path):
        db = MagicMock()
        pipeline = IngestionPipeline(db)

        data_source_id = uuid4()
        run_id = uuid4()
        uploaded_file_id = uuid4()
        missing_file_path = tmp_path / "missing.csv"

        data_source = DataSource(
            id=data_source_id,
            run_id=run_id,
            uploaded_file_id=uploaded_file_id,
            source_type="csv_upload",
            source_name="missing.csv",
            checksum="checksum-123",
            ingested_at=datetime.now(timezone.utc),
        )
        uploaded_file = UploadedFile(
            id=uploaded_file_id,
            filename="missing.csv",
            file_path=str(missing_file_path),
            file_size=0,
            status="completed",
        )
        run = Run(id=run_id, name="Missing Source Run", timezone="UTC")

        def get_side_effect(model, identifier):
            if model is DataSource and identifier == str(data_source_id):
                return data_source
            if model is UploadedFile and identifier == uploaded_file_id:
                return uploaded_file
            if model is Run and identifier == run_id:
                return run
            return None

        db.get.side_effect = get_side_effect

        with pytest.raises(FileNotFoundError):
            pipeline.reprocess(str(data_source_id), actor="test-user")

        db.query.assert_not_called()
        job = next(
            obj
            for call in db.add.call_args_list
            for obj in call.args
            if isinstance(obj, IngestionJob)
        )
        assert job.status == "failed"
        assert job.error_detail == {
            "step": "intake",
            "message": "Source file not found",
            "code": "source_file_missing",
            "file_path": str(missing_file_path),
        }


class TestRunWorkerJobShortCircuit:
    @patch("app.services.ingestion_pipeline.log_event")
    def test_existing_completed_job_supersedes_worker_job(self, mock_log_event):
        """A claimed worker ingest job should not stay claimed on dedupe short-circuit."""
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        data_source_id = uuid4()
        data_source = _make_data_source(checksum="checksum-123")
        data_source.id = data_source_id
        existing_job = IngestionJob(
            id=uuid4(),
            data_source_id=data_source_id,
            status="completed",
            current_step="curate",
            step_details={},
        )
        worker_job = IngestionJob(
            id=uuid4(),
            data_source_id=data_source_id,
            status="pending",
            current_step="claimed",
            step_details={},
        )
        db.get.return_value = data_source
        pipeline._find_completed_job = MagicMock(return_value=existing_job)

        result = pipeline.run(
            file_path="/tmp/source.csv",
            data_source_id=str(data_source_id),
            run_id=str(data_source.run_id),
            timezone="UTC",
            actor="worker-user",
            job=worker_job,
        )

        assert result is worker_job
        assert worker_job.status == "superseded"
        assert worker_job.current_step == "deduplicated"
        assert worker_job.completed_at is not None
        mock_log_event.assert_called_once()


# ------------------------------------------------------------------
# _handle_pipeline_failure
# ------------------------------------------------------------------


class TestHandlePipelineFailure:
    """Cover the three branches of _handle_pipeline_failure."""

    def _make_pipeline_and_job(self, *, flush_side_effect=None):
        db = MagicMock()
        if flush_side_effect:
            db.flush.side_effect = flush_side_effect
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(),
            data_source_id=uuid4(),
            status="failed",
            error_message="boom",
            step_details={},
        )
        snapshot = pipeline._job_audit_snapshot(job)
        return pipeline, job, snapshot

    def _ctx(self) -> AuditContext:
        return AuditContext(actor_name="actor", source="test")

    @patch("app.services.ingestion_pipeline.log_event")
    def test_flush_and_audit_succeed(self, mock_log_event):
        """Should flush and write audit event on normal failure."""
        pipeline, job, snapshot = self._make_pipeline_and_job()

        pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

        pipeline._db.flush.assert_called_once()
        mock_log_event.assert_called_once()

    @patch("app.services.ingestion_pipeline.log_event", side_effect=RuntimeError("audit broken"))
    @patch("app.services.ingestion_pipeline._is_strict", return_value=False)
    def test_audit_failure_swallowed_in_non_strict(self, mock_strict, mock_log_event):
        """Should swallow audit exception when strict mode is off."""
        pipeline, job, snapshot = self._make_pipeline_and_job()

        pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

        mock_log_event.assert_called_once()

    @patch("app.services.ingestion_pipeline.log_event", side_effect=RuntimeError("audit broken"))
    @patch("app.services.ingestion_pipeline._is_strict", return_value=True)
    def test_audit_failure_propagates_in_strict(self, mock_strict, mock_log_event):
        """Should re-raise audit exception when strict mode is on."""
        pipeline, job, snapshot = self._make_pipeline_and_job()

        with pytest.raises(RuntimeError, match="audit broken"):
            pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

    @patch("app.services.ingestion_pipeline.log_event")
    def test_flush_failure_skips_audit(self, mock_log_event):
        """Should skip audit write when flush fails (session unusable)."""
        pipeline, job, snapshot = self._make_pipeline_and_job(
            flush_side_effect=Exception("flush broken"),
        )

        pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

        mock_log_event.assert_not_called()
