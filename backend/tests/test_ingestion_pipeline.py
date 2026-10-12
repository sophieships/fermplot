"""Unit tests for the staged ingestion pipeline steps."""

import json
import tempfile
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pandas as pd
import pytest

from app.core.csv_processor import CSVProcessor
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import (
    CurationAction,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    UploadedFile,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.unit_resolution import UnitResolver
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
        workspace_id=LEGACY_QUARANTINE_ID,
        run_id=run_id or uuid4(),
        source_type="csv_upload",
        source_name="test.csv",
        checksum=checksum,
        ingested_at=datetime.now(timezone.utc),
    )
    return ds


def _make_data_source_for_id(data_source_id):
    ds = _make_data_source()
    ds.id = data_source_id
    return ds


def _load_fixture_normalized_rows(
    fixture_name: str,
    column_name: str,
    measurement_type_id,
    data_source_id,
    job_id,
) -> list[MeasurementNormalized]:
    path = Path(__file__).resolve().parents[1] / "sample-data" / "v2" / "qa" / fixture_name
    raw_records = CSVProcessor(db=None, require_db=False).parse_to_raw(str(path))["raw_records"]
    return [
        MeasurementNormalized(
            id=uuid4(),
            acquisition_id=measurement_type_id,
            raw_measurement_id=uuid4(),
            job_id=job_id,
            data_source_id=data_source_id,
            measurement_type_id=measurement_type_id,
            time_hours=record.get("time_hours"),
            value_numeric=record.get("value_numeric"),
            quality="good",
        )
        for record in raw_records
        if record["column_name"] == column_name
    ]


class TestStepIntake:
    def test_intake_records_file_path(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
        ds = _make_data_source()

        df = pd.DataFrame({"Time (h)": [0.0], "A": [1.0]})
        file_path = _write_csv(df)

        pipeline._step_intake(job, file_path, ds)

        assert job.step_details is not None
        assert "intake" in job.step_details
        assert job.step_details["intake"]["file_path"] == file_path

    def test_intake_fails_on_missing_file(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
        ds = _make_data_source()

        with pytest.raises(FileNotFoundError):
            pipeline._step_intake(job, "/nonexistent/file.csv", ds)

        assert job.error_detail == {
            "step": "intake",
            "message": "Source file not found",
            "code": "source_file_missing",
            "file_path": "/nonexistent/file.csv",
        }


class TestResetGeneration:
    def test_reset_keeps_worker_and_intake_and_drops_later_steps(self):
        pipeline = IngestionPipeline(MagicMock())
        job = IngestionJob(
            id=uuid4(),
            data_source_id=uuid4(),
            status="running",
            step_details={
                "worker": {"attempt": 2},
                "intake": {"file_path": "/uploads/a.csv", "elapsed_seconds": 0.25},
                "parse": {"rows_parsed": 7},
            },
        )

        pipeline._reset_generation(job)

        assert job.step_details == {
            "worker": {"attempt": 2},
            "intake": {"file_path": "/uploads/a.csv", "elapsed_seconds": 0.25},
        }

    def test_file_path_falls_back_to_intake_recorded_before_reset(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        file_path = _write_csv(pd.DataFrame({"Time (h)": [0.0], "A": [1.0]}))
        data_source = _make_data_source()
        data_source.uploaded_file_id = uuid4()
        db.get.return_value = UploadedFile(
            id=data_source.uploaded_file_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            filename="a.csv",
            file_path=None,
            file_size=1,
            status="completed",
        )
        job = IngestionJob(
            id=uuid4(), data_source_id=data_source.id, status="running", step_details={}
        )
        pipeline._step_intake(job, file_path, data_source)
        pipeline._reset_generation(job)
        db.query.return_value.filter.return_value.order_by.return_value.first.return_value = job

        assert pipeline._resolve_file_path_for_data_source(data_source) == file_path




def _capture_bulk_inserts():
    """Patch the bulk seam and collect each batch of transient ORM rows it receives."""
    batches: list[list] = []
    patcher = patch(
        "app.services.ingestion_pipeline.insert_models_in_batches",
        side_effect=lambda _db, rows: batches.append(list(rows)),
    )
    return batches, patcher


class TestStepParse:
    def test_parse_creates_raw_records(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
        source = DataSource(
            id=job.data_source_id, run_id=uuid4(), workspace_id=LEGACY_QUARANTINE_ID,
            source_kind="timeseries", parser_version="fermplot_csv_v2",
            timestamp_policy="strict_iso8601_v1",
        )
        db.get.side_effect = lambda model, _id: (
            source if model is DataSource else Run(id=source.run_id)
        )
        db.scalar.return_value = None

        df = pd.DataFrame({"Time (h)": [0.0, 1.0], "OD 600": [0.1, 0.5]})
        file_path = _write_csv(df)

        batches, patcher = _capture_bulk_inserts()
        with patcher:
            pipeline._step_parse(job, file_path, str(source.id))

        assert len(batches) == 1
        assert len(batches[0]) == 2
        assert all(row.id is not None for row in batches[0])
        assert len({row.acquisition_id for row in batches[0]}) == 1
        assert all(row.acquisition_source_segment_id is not None for row in batches[0])
        assert "parse" in job.step_details
        assert job.step_details["parse"]["rows_parsed"] == 2

    def test_parse_fails_on_bad_csv(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

        tmpdir = tempfile.mkdtemp()
        p = Path(tmpdir) / "bad.csv"
        p.write_text("A,B\n1,2\n")

        pipeline._step_parse(job, str(p), str(uuid4()))
        assert job.step_details["parse"]["rows_parsed"] == 0


class TestStepValidate:
    def test_interleaved_acquisitions_keep_independent_flatline_evaluations(self):
        metric = MeasurementType(
            id=uuid4(), code="probe", name="Probe",
            quality_rules=[{
                "rule": "flatline", "params": {"min_consecutive": 3, "epsilon": 0},
                "severity": "warn",
            }],
        )
        acquisition_ids = [uuid4(), uuid4()]
        rows = [
            MeasurementNormalized(
                id=uuid4(), acquisition_id=acquisition_ids[index % 2],
                measurement_type_id=metric.id, time_hours=float(index),
                value_numeric=1.0 if index % 2 == 0 else 100.0, quality="good",
            )
            for index in range(6)
        ]
        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [rows, [metric]]
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

        IngestionPipeline(db)._step_validate(job)

        assert all(row.quality == "suspect" for row in rows)
        assert [[flag["rule"] for flag in row.validation_flags] for row in rows] == [
            ["flatline"] for _ in rows
        ]

    def test_validate_flags_out_of_range(self):
        mt = MeasurementType(
            id=uuid4(),
            code="temperature",
            name="Temperature",
            valid_range_min=0.0,
            valid_range_max=100.0,
        )

        norm = MeasurementNormalized(
            id=uuid4(),
            acquisition_id=mt.id,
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
            [norm],
            [mt],
            [_make_data_source_for_id(norm.data_source_id)],
        ]

        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

        pipeline._step_validate(job)

        assert norm.quality == "suspect"
        assert norm.validation_flags is not None
        assert len(norm.validation_flags) == 1
        assert norm.validation_flags[0]["rule"] == "above_range"
        assert norm.validation_flags[0]["severity"] == "warn"
        assert norm.validation_flags[0]["params"]["value"] == 150.0
        assert job.step_details["validate"]["rows_flagged"] == 1

    def test_validate_passes_good_values(self):
        mt = MeasurementType(
            id=uuid4(),
            code="ph",
            name="pH",
            valid_range_min=0.0,
            valid_range_max=14.0,
        )

        norm = MeasurementNormalized(
            id=uuid4(),
            acquisition_id=mt.id,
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
            [_make_data_source_for_id(norm.data_source_id)],
        ]

        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

        pipeline._step_validate(job)

        assert norm.quality == "good"
        assert norm.validation_flags is None
        assert job.step_details["validate"]["rows_flagged"] == 0

    def test_validate_uses_configured_quality_rules(self):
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
                acquisition_id=mt.id,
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
            [_make_data_source_for_id(data_source_id)],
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

    @pytest.mark.parametrize(
        (
            "fixture_name",
            "metric_name",
            "rule_config",
            "expected_rule_names",
            "valid_range",
        ),
        [
            (
                "run_1002_do_probe_spike.csv",
                "DO (%)",
                {"rule": "spike", "params": {"window": 13, "threshold_sigma": 4.0}},
                {"spike"},
                None,
            ),
            (
                "run_1003_ph_probe_flatline.csv",
                "pH",
                {"rule": "flatline", "params": {"min_consecutive": 10, "epsilon": 0.01}},
                {"flatline"},
                None,
            ),
            (
                "run_1004_temp_warmup.csv",
                "Temperature (C)",
                {"rule": "warmup", "params": {"duration_hours": 0.25}},
                {"warmup"},
                None,
            ),
            (
                "run_1005_negative_glucose.csv",
                "Glucose (g/L)",
                {"rule": "impossible", "params": {"hard_min": -0.05}},
                {"impossible"},
                None,
            ),
            (
                "run_1006_range_excursion.csv",
                "Temperature (C)",
                {"rule": "range", "params": {}},
                {"above_range", "below_range"},
                (30.0, 39.0),
            ),
        ],
    )
    def test_validate_flags_expected_v2_pathology_fixture(
        self,
        fixture_name,
        metric_name,
        rule_config,
        expected_rule_names,
        valid_range,
    ):
        data_source_id = uuid4()
        job_id = uuid4()
        measurement_type_id = uuid4()
        norm_rows = _load_fixture_normalized_rows(
            fixture_name,
            metric_name,
            measurement_type_id,
            data_source_id,
            job_id,
        )
        truth_path = (
            Path(__file__).resolve().parents[1]
            / "sample-data"
            / "v2"
            / "qa"
            / fixture_name.replace(".csv", ".truth.json")
        )
        expected = json.loads(truth_path.read_text())["expected_validation_flags"][0]

        mt = MeasurementType(
            id=measurement_type_id,
            code=metric_name.lower().replace(" ", "_"),
            name=metric_name,
            quality_rules=[rule_config | {"severity": "warn"}],
        )
        if valid_range is not None:
            mt.valid_range_min, mt.valid_range_max = valid_range

        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [
            norm_rows,
            [mt],
            [_make_data_source_for_id(data_source_id)],
        ]

        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=job_id,
            data_source_id=data_source_id,
            status="running",
            step_details={},
        )

        pipeline._step_validate(job)

        flagged_rows = [row for row in norm_rows if row.validation_flags]
        assert flagged_rows
        assert all(row.quality == "suspect" for row in flagged_rows)
        flagged_rules = {
            flag["rule"] for row in flagged_rows for flag in row.validation_flags or []
        }
        assert flagged_rules & expected_rule_names

        flagged_times = {round(float(row.time_hours), 2) for row in flagged_rows}
        if expected["time_hours"] is not None:
            assert expected["time_hours"] in flagged_times
        else:
            assert expected["start_h"] in flagged_times
            assert expected["end_h"] in flagged_times
        assert job.step_details["validate"]["rows_flagged"] == len(flagged_rows)

    def test_validate_leaves_clean_v2_fixture_unflagged(self):
        data_source_id = uuid4()
        job_id = uuid4()
        metric_configs = {
            "DO (%)": {
                "rule": "spike",
                "params": {"window": 13, "threshold_sigma": 4.0},
            },
            "pH": {
                "rule": "flatline",
                "params": {"min_consecutive": 10, "epsilon": 0.01},
            },
            "Temperature (C)": {
                "rule": "range",
                "params": {},
            },
        }
        norm_rows: list[MeasurementNormalized] = []
        metric_types: list[MeasurementType] = []
        for metric_name, rule_config in metric_configs.items():
            measurement_type_id = uuid4()
            norm_rows.extend(
                _load_fixture_normalized_rows(
                    "run_1001_clean.csv",
                    metric_name,
                    measurement_type_id,
                    data_source_id,
                    job_id,
                )
            )
            mt = MeasurementType(
                id=measurement_type_id,
                code=metric_name.lower().replace(" ", "_"),
                name=metric_name,
                quality_rules=[rule_config | {"severity": "warn"}],
            )
            if metric_name == "Temperature (C)":
                mt.valid_range_min = 30.0
                mt.valid_range_max = 39.0
            metric_types.append(mt)

        db = MagicMock()
        db.query.return_value.filter.return_value.all.side_effect = [
            norm_rows,
            metric_types,
            [_make_data_source_for_id(data_source_id)],
        ]

        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=job_id,
            data_source_id=data_source_id,
            status="running",
            step_details={},
        )

        pipeline._step_validate(job)

        assert all(row.validation_flags is None for row in norm_rows)
        assert all(row.quality == "good" for row in norm_rows)
        assert job.step_details["validate"]["rows_flagged"] == 0


class TestNormalizationHelpers:
    @pytest.mark.parametrize("time_source", ["export", "projected"])
    def test_normalize_raw_measurement_preserves_original_value_and_unit(self, time_source):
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
            base_unit_id=celsius.id,
        )
        fahrenheit.set_conversion_factor(Fraction(5, 9))
        fahrenheit.set_conversion_offset(Fraction(-160, 9))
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
            unit_resolution="resolved",
            unit_symbol_raw="°F",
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
            raw_metadata={"time_source": time_source},
        )

        pipeline = IngestionPipeline(MagicMock())
        normalized = pipeline._normalize_raw_measurement(
            raw,
            mapping,
            measurement_type,
            "UTC",
            UnitResolver([celsius, fahrenheit]),
        )

        assert normalized.time_source == time_source
        assert normalized.original_value == 68.0
        assert normalized.original_unit_id == fahrenheit.id
        assert normalized.measurement_type_version == 3
        measurement_type.current_version = 4
        assert normalized.measurement_type_version == 3
        assert normalized.unit_id == celsius.id
        assert normalized.unit_resolution == "resolved"
        assert normalized.value_numeric == 20.0
        assert normalized.norm_metadata == {
            "unit_normalized": True,
            "source_unit_symbol": "°F",
            "target_unit_symbol": "°C",
            "conversion_rule": "°F[5/9,-160/9]>°C|°C",
        }


class TestStepCurate:
    def test_curate_refreshes_run_temporal_boundaries(self):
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
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            source_type="csv_upload",
            checksum="abc123",
        )
        data_source.uploaded_file_id = uploaded_file_id
        run = Run(name="Test Run")
        run.id = run_id

        db = MagicMock()
        db.query.return_value.join.return_value = db.query.return_value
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

        batches, patcher = _capture_bulk_inserts()
        with patcher:
            pipeline._step_curate(job, str(run_id), "UTC", str(data_source_id))

        curated_batch = batches[-1]
        assert curated_batch[0].file_id == uploaded_file_id
        assert curated_batch[0].run_id == str(run_id)
        assert curated_batch[0].measurement_type_version == 4
        assert job.step_details["curate"]["rows_curated"] == 1

    def test_curate_propagates_summary_quality_from_normalized_row(self):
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
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            source_type="csv_upload",
            checksum="abc123",
        )
        run = Run(name="Test Run")
        run.id = run_id

        db = MagicMock()
        db.query.return_value.join.return_value = db.query.return_value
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

        batches, patcher = _capture_bulk_inserts()
        with patcher:
            pipeline._step_curate(job, str(run_id), "UTC", str(data_source_id))

        curated_batch = batches[-1]
        assert len(curated_batch) == 1
        assert curated_batch[0].quality == "suspect"
        assert curated_batch[0].normalized_measurement_id == normalized_id


class TestStepDetails:
    def test_record_step_omits_memory_when_timing_is_disabled(self, monkeypatch):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
        memory = MagicMock(side_effect=AssertionError("disabled ingestion must not sample RSS"))
        monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "false")
        monkeypatch.setattr("app.services.ingestion_pipeline.process_memory_bytes", memory)
        monkeypatch.setattr("app.services.ingestion_pipeline.time.monotonic", lambda: 12.5)

        pipeline._record_step(job, "parse", 10.0, {"rows_parsed": 3})

        assert job.step_details == {
            "parse": {"rows_parsed": 3, "elapsed_seconds": 2.5},
        }
        memory.assert_not_called()

    def test_record_step_includes_memory_when_timing_is_enabled(self, monkeypatch):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
        memory = MagicMock(
            return_value={
                "process_rss_bytes": 1024,
                "process_rss_source": "proc_self_statm_pages",
                "process_rss_high_water_bytes": 2048,
                "process_rss_high_water_source": "getrusage_kib",
            }
        )
        monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "true")
        monkeypatch.setattr("app.services.ingestion_pipeline.process_memory_bytes", memory)
        monkeypatch.setattr("app.services.ingestion_pipeline.time.monotonic", lambda: 12.5)

        pipeline._record_step(job, "parse", 10.0, {"rows_parsed": 3})

        assert job.step_details == {
            "parse": {
                "rows_parsed": 3,
                "elapsed_seconds": 2.5,
                "process_rss_bytes": 1024,
                "process_rss_source": "proc_self_statm_pages",
                "process_rss_high_water_bytes": 2048,
                "process_rss_high_water_source": "getrusage_kib",
            }
        }
        memory.assert_called_once_with()


class TestFailStep:
    def test_fail_step_records_error(self):
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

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
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            uploaded_file_id=uploaded_file_id,
            source_type="csv_upload",
            source_name="stored.csv",
            checksum="checksum-123",
            ingested_at=datetime.now(timezone.utc),
        )
        uploaded_file = UploadedFile(
            id=uploaded_file_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            filename="stored.csv",
            file_path=str(file_path),
            file_size=file_path.stat().st_size,
            status="completed",
        )
        run = Run(
            id=run_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            name="Stored Run",
            timezone="UTC",
        )

        def get_side_effect(model, identifier):
            if model is DataSource and identifier == str(data_source_id):
                return data_source
            if model is UploadedFile and identifier == uploaded_file_id:
                return uploaded_file
            if model is Run and str(identifier) == str(run_id):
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
            if model is Measurement:
                # A non-empty staged generation, so reprocess reaches the replacement.
                query.count.return_value = 1
                return query

            if model is CurationAction:
                query.all.return_value = []
                return query

            return query

        db.query.side_effect = query_side_effect

        intake_calls: list[str] = []
        parse_calls: list[str] = []

        def record_intake(job, resolved_file_path, ds):
            intake_calls.append(resolved_file_path)

        def record_parse(job, resolved_file_path, resolved_data_source_id, interpretation):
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
            str(arg) for call in metric_mapping_query.filter.call_args_list for arg in call.args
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
            workspace_id=LEGACY_QUARANTINE_ID,
            run_id=run_id,
            uploaded_file_id=uploaded_file_id,
            source_type="csv_upload",
            source_name="missing.csv",
            checksum="checksum-123",
            ingested_at=datetime.now(timezone.utc),
        )
        uploaded_file = UploadedFile(
            id=uploaded_file_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            filename="missing.csv",
            file_path=str(missing_file_path),
            file_size=0,
            status="completed",
        )
        run = Run(
            id=run_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            name="Missing Source Run",
            timezone="UTC",
        )

        def get_side_effect(model, identifier):
            if model is DataSource and identifier == str(data_source_id):
                return data_source
            if model is UploadedFile and identifier == uploaded_file_id:
                return uploaded_file
            if model is Run and str(identifier) == str(run_id):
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
        run = Run(
            id=data_source.run_id,
            workspace_id=LEGACY_QUARANTINE_ID,
            name="Short-circuit run",
        )
        db.get.side_effect = lambda model, identifier: {
            DataSource: data_source,
            Run: run,
        }.get(model)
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




class TestCompleteJob:
    @patch("app.services.ingestion_pipeline.log_event")
    def test_worker_audit_uses_nested_workspace_snapshot(self, mock_log_event):
        workspace_id = uuid4()
        db = MagicMock()
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(),
            data_source_id=uuid4(),
            status="running",
            step_details={"worker": {"workspace_id": str(workspace_id)}},
        )
        snapshot = pipeline._job_audit_snapshot(job)

        pipeline._complete_job(
            job,
            AuditContext(actor_name="actor", source="worker"),
            snapshot,
        )

        assert mock_log_event.call_args.kwargs["workspace_id"] == workspace_id


class TestEmptyIngestionFinalisation:
    """A parse that normalized nothing must not finish as a completed job."""

    def _pipeline(self, *, step_details, catalog_size=170, curated_rows=0):
        run = Run(id=uuid4(), workspace_id=LEGACY_QUARANTINE_ID, name="run", status="completed")
        uploaded_file = UploadedFile(
            id=uuid4(),
            workspace_id=LEGACY_QUARANTINE_ID,
            filename="run.csv",
            file_size=1,
            status="completed",
            upload_metadata={"total_rows": 2021},
        )
        data_source = _make_data_source(run_id=run.id)
        data_source.uploaded_file_id = uploaded_file.id

        def _query(model, *_args):
            result = MagicMock()
            if model is MeasurementType:
                result.count.return_value = catalog_size
            elif model is Measurement:
                result.filter.return_value.count.return_value = curated_rows
            return result

        rows = {DataSource: data_source, UploadedFile: uploaded_file, Run: run}
        db = MagicMock()
        db.query.side_effect = _query
        db.get.side_effect = lambda model, _ident: rows.get(model)

        job = IngestionJob(
            id=uuid4(),
            data_source_id=data_source.id,
            status="running",
            step_details=step_details,
        )
        pipeline = IngestionPipeline(db)
        return pipeline, job, run, uploaded_file

    def _finalize(self, pipeline, job):
        with patch("app.services.ingestion_pipeline.log_event"):
            pipeline._complete_job(
                job,
                AuditContext(actor_name="actor", source="test"),
                pipeline._job_audit_snapshot(job),
            )

    def test_zero_normalized_rows_fails_the_job(self):
        pipeline, job, run, uploaded_file = self._pipeline(
            step_details={
                "parse": {"rows_parsed": 2021},
                "normalize": {
                    "rows_normalized": 0,
                    "columns_resolved": 17,
                    "columns_matched": 0,
                    "unresolved_columns": ["DO (%)", "pH"],
                },
            },
        )

        self._finalize(pipeline, job)

        assert job.status == "failed"
        assert job.error_message.startswith(
            "No CSV columns matched the metric catalog; 0 of 2021 rows normalized"
        )
        assert job.error_detail["code"] == "no_columns_matched_metric_catalog"
        assert job.error_detail["unresolved_columns"] == ["DO (%)", "pH"]
        assert uploaded_file.status == "failed"
        assert uploaded_file.upload_metadata["ingestion_error"] == job.error_message
        assert run.status == "draft"

    def test_empty_catalog_is_named_in_the_error(self):
        pipeline, job, _run, _uploaded_file = self._pipeline(
            step_details={
                "parse": {"rows_parsed": 10},
                "normalize": {"rows_normalized": 0, "unresolved_columns": []},
            },
            catalog_size=0,
        )

        self._finalize(pipeline, job)

        assert "metric catalog is empty" in job.error_message
        assert "app.db.seeds.runner metrics" in job.error_message
        assert job.error_detail["metric_catalog_size"] == 0

    def test_normalized_rows_complete_normally(self):
        pipeline, job, run, uploaded_file = self._pipeline(
            step_details={
                "parse": {"rows_parsed": 2021},
                "normalize": {"rows_normalized": 2021, "unresolved_columns": []},
            },
        )

        self._finalize(pipeline, job)

        assert job.status == "completed"
        assert job.error_message is None
        assert uploaded_file.status == "completed"
        assert run.status == "completed"

    def test_run_with_other_curated_data_is_not_demoted(self):
        pipeline, job, run, _uploaded_file = self._pipeline(
            step_details={
                "parse": {"rows_parsed": 5},
                "normalize": {"rows_normalized": 0, "unresolved_columns": []},
            },
            curated_rows=1200,
        )

        self._finalize(pipeline, job)

        assert job.status == "failed"
        assert run.status == "completed"

    def test_assay_shaped_job_completes(self):
        pipeline, job, _run, _uploaded_file = self._pipeline(
            step_details={"assay_ingest": {"samples": 4}},
        )

        self._finalize(pipeline, job)

        assert job.status == "completed"

    def test_empty_file_fails_with_no_rows_parsed(self):
        pipeline, job, run, uploaded_file = self._pipeline(
            step_details={
                "parse": {"rows_parsed": 0},
                "normalize": {"rows_normalized": 0, "unresolved_columns": []},
            },
        )

        self._finalize(pipeline, job)

        assert job.status == "failed"
        assert job.error_detail["code"] == "no_rows_parsed"
        assert run.status == "draft"
        assert uploaded_file.status == "failed"
        assert uploaded_file.upload_metadata["ingestion_error_code"] == "no_rows_parsed"




class TestHandlePipelineFailure:
    """Cover the flush and audit outcomes of _handle_pipeline_failure."""

    def _make_pipeline_and_job(self, *, flush_side_effect=None, workspace_id=None):
        db = MagicMock()
        if flush_side_effect:
            db.flush.side_effect = flush_side_effect
        pipeline = IngestionPipeline(db)
        job = IngestionJob(
            id=uuid4(),
            data_source_id=uuid4(),
            status="failed",
            error_message="boom",
            step_details=(
                {"worker": {"workspace_id": str(workspace_id)}}
                if workspace_id is not None
                else {}
            ),
        )
        snapshot = pipeline._job_audit_snapshot(job)
        return pipeline, job, snapshot

    def _ctx(self) -> AuditContext:
        return AuditContext(actor_name="actor", source="test")

    @patch("app.services.ingestion_pipeline.log_event")
    def test_flush_and_audit_succeed(self, mock_log_event):
        workspace_id = uuid4()
        pipeline, job, snapshot = self._make_pipeline_and_job(
            workspace_id=workspace_id,
        )

        pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

        pipeline._db.flush.assert_called_once()
        mock_log_event.assert_called_once()
        assert mock_log_event.call_args.kwargs["workspace_id"] == workspace_id

    @patch("app.services.ingestion_pipeline.log_event", side_effect=RuntimeError("audit broken"))
    @patch("app.services.ingestion_pipeline._is_strict", return_value=False)
    def test_audit_failure_swallowed_in_non_strict(self, mock_strict, mock_log_event):
        pipeline, job, snapshot = self._make_pipeline_and_job()

        pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

        mock_log_event.assert_called_once()

    @patch("app.services.ingestion_pipeline.log_event", side_effect=RuntimeError("audit broken"))
    @patch("app.services.ingestion_pipeline._is_strict", return_value=True)
    def test_audit_failure_propagates_in_strict(self, mock_strict, mock_log_event):
        pipeline, job, snapshot = self._make_pipeline_and_job()

        with pytest.raises(RuntimeError, match="audit broken"):
            pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

    @patch("app.services.ingestion_pipeline.log_event")
    def test_flush_failure_propagates(self, mock_log_event):
        pipeline, job, snapshot = self._make_pipeline_and_job(
            flush_side_effect=RuntimeError("flush broken"),
        )

        with pytest.raises(RuntimeError, match="flush broken"):
            pipeline._handle_pipeline_failure(job, self._ctx(), snapshot)

        mock_log_event.assert_not_called()
