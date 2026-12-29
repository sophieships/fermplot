"""Unit tests for the staged ingestion pipeline steps."""

from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.core.csv_processor import CSVProcessor
from app.core.source_interpretation import SourceInterpretation, current_interpretation
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    AcquisitionSourceSegment,
    AuditAction,
    AuditLog,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Run,
    Unit,
    ValueCondition,
)
from app.services.acquisitions import ensure_source_segment
from app.services.audit_context import AuditContext
from app.services.ingestion_pipeline import (
    CodedIngestionInputError,
    IngestionPipeline,
    NormalizedPoint,
    ParsedPoint,
)
from app.services.unit_resolution import UnitResolver
from tests.ingestion_job_fixtures import stored_source as stored_source


def _load_fixture_normalized_rows(
    fixture_name: str,
    column_name: str,
    measurement_type_id,
) -> list[NormalizedPoint]:
    path = Path(__file__).resolve().parents[1] / "sample-data" / "v2" / "qa" / fixture_name
    raw_records = CSVProcessor().parse_to_raw(str(path))["raw_records"]
    segment_id = uuid4()
    return [
        NormalizedPoint(
            job_id=segment_id,
            data_source_id=segment_id,
            acquisition_id=measurement_type_id,
            acquisition_source_segment_id=segment_id,
            row_index=record["row_index"],
            column_name=column_name,
            measurement_type_id=measurement_type_id,
            measurement_type_version=1,
            metric_mapping_id=None,
            time_hours=record.get("time_hours"),
            ts_utc=record.get("ts_utc"),
            time_source="export",
            timezone=None,
            unit_id=None,
            unit_resolution="absent",
            original_unit_id=None,
            value_numeric=record.get("value_numeric"),
            original_value=record.get("value_numeric"),
            value_condition=ValueCondition.FINITE,
            quality="good",
        )
        for record in raw_records
        if record["column_name"] == column_name
    ]


def _make_norm_point(**overrides) -> NormalizedPoint:
    defaults: dict[str, Any] = {
        "job_id": uuid4(),
        "data_source_id": uuid4(),
        "acquisition_id": uuid4(),
        "acquisition_source_segment_id": uuid4(),
        "row_index": 0,
        "column_name": "OD 600",
        "measurement_type_id": uuid4(),
        "measurement_type_version": 1,
        "metric_mapping_id": None,
        "time_hours": 1.0,
        "ts_utc": None,
        "time_source": "export",
        "timezone": None,
        "unit_id": None,
        "unit_resolution": "absent",
        "original_unit_id": None,
        "value_numeric": 1.0,
        "original_value": 1.0,
        "value_condition": ValueCondition.FINITE,
        "quality": "good",
    }
    defaults.update(overrides)
    return NormalizedPoint(**defaults)


def _catalog_metric(db, code: str) -> MeasurementType:
    return db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()


class TestStepIntake:
    def test_intake_fails_on_missing_file(self):
        pipeline = IngestionPipeline(Session())
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
        ds = DataSource(id=job.data_source_id)

        with pytest.raises(FileNotFoundError):
            pipeline._step_intake(job, "/nonexistent/file.csv", ds)

        assert job.error_detail == {
            "step": "intake",
            "message": "Source file not found",
            "code": "source_file_missing",
            "file_path": "/nonexistent/file.csv",
        }


@pytest.mark.integration
def test_reset_keeps_worker_and_intake_and_drops_later_steps(stored_source):
    db, _source, job = stored_source
    kept = {
        **job.step_details,
        "intake": {"file_path": "/uploads/a.csv", "elapsed_seconds": 0.25},
    }
    job.step_details = {**kept, "parse": {"rows_parsed": 7}}

    IngestionPipeline(db)._reset_generation(job)

    assert job.step_details == kept


@pytest.mark.integration
class TestStepParse:
    def test_parse_creates_parsed_points(self, stored_source, write_csv):
        db, source, job = stored_source
        df = pd.DataFrame({"Time (h)": [0.0, 1.0], "OD 600": [0.1, 0.5]})

        _origin, points = IngestionPipeline(db)._step_parse(job, write_csv(df), str(source.id))

        assert len(points) == 2
        segment = db.scalars(
            select(AcquisitionSourceSegment).where(
                AcquisitionSourceSegment.data_source_id == source.id
            )
        ).one()
        assert {
            (point.acquisition_id, point.acquisition_source_segment_id) for point in points
        } == {(segment.acquisition_id, segment.id)}
        assert job.step_details["parse"]["rows_parsed"] == 2

    @pytest.mark.parametrize(
        ("csv_text", "run_origin", "expected"),
        [
            ("Time (h),OD 600\n0.5,0.1\n", None, [None]),
            (
                "Time (h),OD 600\n0.5,0.1\n",
                datetime(2025, 1, 15, 6, tzinfo=timezone.utc),
                [{"time_source": "projected"}],
            ),
            (
                "Timestamp,OD 600\n2025-01-15T08:00:00,0.1\n2025-01-15T10:00:00+02:00,0.2\n",
                None,
                [
                    {"timestamp_timezone": "Europe/Berlin", "source_offset": None},
                    {"timestamp_timezone": None, "source_offset": "+02:00"},
                ],
            ),
        ],
    )
    def test_parse_preserves_the_raw_metadata_of_each_record(
        self, stored_source, write_csv, csv_text, run_origin, expected
    ):
        db, source, job = stored_source
        if run_origin is not None:
            run = db.get_one(Run, source.run_id)
            run.origin_ts_utc, run.origin_kind = run_origin, "declared"

        _origin, points = IngestionPipeline(db)._step_parse(
            job,
            write_csv(csv_text),
            str(source.id),
            current_interpretation("timeseries", "Europe/Berlin"),
        )

        assert [point.raw_metadata for point in points] == expected

    @pytest.mark.parametrize(
        ("parser_version", "timestamp_policy", "message"),
        [
            (
                "fermplot_csv_v9",
                "strict_iso8601_v1",
                (
                    "Stored source interpretation requires unavailable parser profile "
                    "'fermplot_csv_v9'/'strict_iso8601_v1'"
                ),
            ),
            (
                "fermplot_csv_v2",
                "strict_iso8601_v1",
                (
                    "Stored source interpretation requires unavailable parser profile "
                    "'fermplot_csv_v2'/'strict_iso8601_v1'"
                ),
            ),
            (
                "fermplot_csv_v3",
                "strict_iso8601_v9",
                (
                    "Stored source interpretation requires unavailable parser profile "
                    "'fermplot_csv_v3'/'strict_iso8601_v9'"
                ),
            ),
        ],
    )
    def test_parse_refuses_a_profile_no_registered_producer_implements(
        self, stored_source, write_csv, parser_version, timestamp_policy, message
    ):
        db, source, job = stored_source
        profile = SourceInterpretation(
            kind="timeseries",
            timezone="UTC",
            timestamp_policy=timestamp_policy,
            parser_version=parser_version,
        )

        with pytest.raises(CodedIngestionInputError) as refused:
            IngestionPipeline(db)._step_parse(
                job, write_csv("Time (h),OD 600\n0,0.1\n"), str(source.id), profile
            )

        assert refused.value.code == "source_interpretation_unsupported"
        assert job.error_detail == {
            "step": "parse",
            "message": message,
            "code": "source_interpretation_unsupported",
            "parser_version": parser_version,
            "timestamp_policy": timestamp_policy,
        }

    def test_parse_stores_the_structure_refusal_on_the_job(self, stored_source, write_csv):
        db, source, job = stored_source

        with pytest.raises(CodedIngestionInputError) as refused:
            IngestionPipeline(db)._step_parse(
                job, write_csv("Time (h),OD 600\n0.0,0.1,7\n"), str(source.id)
            )

        assert refused.value.code == "csv_parse_invalid"
        assert job.error_detail == {
            "step": "parse",
            "message": "CSV data rows have more fields than the header",
            "code": "csv_parse_invalid",
            "failure": "extra_fields",
            "header_fields": 2,
        }

    def test_parse_refuses_a_file_with_no_time_column(self, stored_source, write_csv):
        db, source, job = stored_source

        with pytest.raises(CodedIngestionInputError) as refused:
            IngestionPipeline(db)._step_parse(
                job,
                write_csv("A,B\n1,2\n"),
                str(source.id),
                current_interpretation("timeseries", "UTC"),
            )

        assert refused.value.code == "csv_time_column_missing"
        assert job.error_detail["code"] == "csv_time_column_missing"
        assert job.error_detail["headers"] == ["A", "B"]


@pytest.mark.integration
class TestStepValidate:
    def test_interleaved_acquisitions_keep_independent_flatline_evaluations(self, stored_source):
        db, _source, job = stored_source
        metric = MeasurementType(
            id=uuid4(),
            code="probe",
            name="Probe",
            quality_rules=[
                {
                    "rule": "flatline",
                    "params": {"min_consecutive": 3, "epsilon": 0},
                    "severity": "warn",
                }
            ],
        )
        acquisition_ids = [uuid4(), uuid4()]
        rows = [
            _make_norm_point(
                acquisition_id=acquisition_ids[index % 2],
                measurement_type_id=metric.id,
                row_index=index,
                time_hours=float(index),
                value_numeric=1.0 if index % 2 == 0 else 100.0,
            )
            for index in range(6)
        ]
        db.add(metric)
        db.flush()

        IngestionPipeline(db)._step_validate(job, rows)

        assert all(row.quality == "good" for row in rows)
        assert [[flag["rule"] for flag in row.validation_flags] for row in rows] == [
            ["flatline"] for _ in rows
        ]

    def test_validate_flags_out_of_range(self, stored_source):
        db, _source, job = stored_source
        mt = MeasurementType(
            id=uuid4(),
            code="temperature_checked",
            name="Temperature",
            valid_range_min=0.0,
            valid_range_max=100.0,
        )

        norm = _make_norm_point(
            acquisition_id=mt.id,
            measurement_type_id=mt.id,
            time_hours=1.0,
            value_numeric=150.0,
        )

        db.add(mt)
        db.flush()

        pipeline = IngestionPipeline(db)

        pipeline._step_validate(job, [norm])

        assert norm.quality == "suspect"
        assert norm.validation_flags is not None
        assert len(norm.validation_flags) == 1
        assert norm.validation_flags[0]["rule"] == "above_range"
        assert norm.validation_flags[0]["severity"] == "warn"
        assert norm.validation_flags[0]["params"]["value"] == 150.0
        assert job.step_details["validate"]["rows_flagged"] == 1

    def test_validate_passes_good_values(self, stored_source):
        db, _source, job = stored_source
        mt = MeasurementType(
            id=uuid4(),
            code="ph_checked",
            name="pH",
            valid_range_min=0.0,
            valid_range_max=14.0,
        )

        norm = _make_norm_point(
            acquisition_id=mt.id,
            measurement_type_id=mt.id,
            time_hours=1.0,
            value_numeric=7.2,
        )

        db.add(mt)
        db.flush()

        pipeline = IngestionPipeline(db)

        pipeline._step_validate(job, [norm])

        assert norm.quality == "good"
        assert norm.validation_flags is None
        assert job.step_details["validate"]["rows_flagged"] == 0

    def test_validate_stores_a_spike_with_default_info_severity(self, stored_source):
        db, _source, job = stored_source
        mt = MeasurementType(
            id=uuid4(),
            code="do_percent_checked",
            name="Dissolved Oxygen",
            quality_rules=[
                {
                    "rule": "spike",
                    "params": {"window": 5, "threshold_sigma": 4.0},
                }
            ],
        )
        norms = [
            _make_norm_point(
                acquisition_id=mt.id,
                measurement_type_id=mt.id,
                row_index=index,
                time_hours=float(index),
                value_numeric=value,
            )
            for index, value in enumerate([10.0, 10.1, 9.9, 10.0, 10.1, 25.0])
        ]

        db.add(mt)
        db.flush()

        pipeline = IngestionPipeline(db)

        pipeline._step_validate(job, norms)

        assert norms[5].quality == "good"
        assert norms[5].validation_flags is not None
        assert norms[5].validation_flags[0]["rule"] == "spike"
        assert norms[5].validation_flags[0]["severity"] == "info"
        assert job.step_details["validate"]["rows_flagged"] == 1

    @pytest.mark.parametrize(
        ("fixture_name", "metric_name", "metric_code", "flagged", "suspect_times"),
        [
            (
                "run_1002_do_probe_spike.csv",
                "DO (%)",
                "do",
                {(7.75, "spike"), (12.5, "spike")},
                set(),
            ),
            (
                "run_1003_ph_probe_flatline.csv",
                "pH",
                "ph",
                {(round(24.0 + index * 0.25, 2), "flatline") for index in range(97)},
                set(),
            ),
            (
                "run_1004_temp_warmup.csv",
                "Temperature (C)",
                "temperature",
                {(0.0, "warmup")},
                set(),
            ),
            (
                "run_1005_negative_glucose.csv",
                "Glucose (g/L)",
                "glucose",
                {(12.05, "impossible")},
                {12.05},
            ),
            (
                "run_1006_range_excursion.csv",
                "Temperature (C)",
                "temperature",
                set(),
                set(),
            ),
        ],
    )
    def test_seeded_rules_distinguish_advisories_from_impossible_values(
        self, stored_source, fixture_name, metric_name, metric_code, flagged, suspect_times
    ):
        db, _source, job = stored_source
        seed_metrics(db)
        mt = _catalog_metric(db, metric_code)
        norm_rows = _load_fixture_normalized_rows(fixture_name, metric_name, mt.id)

        IngestionPipeline(db)._step_validate(job, norm_rows)

        flagged_rows = [row for row in norm_rows if row.validation_flags]
        assert {
            (round(float(row.time_hours), 2), flag["rule"], flag["severity"])
            for row in flagged_rows
            for flag in row.validation_flags
        } == {(time_hours, rule, "warn") for time_hours, rule in flagged}
        assert {
            round(float(row.time_hours), 2) for row in norm_rows if row.quality == "suspect"
        } == (suspect_times)
        assert job.step_details["validate"]["rows_flagged"] == len(flagged)

    def test_seeded_default_rules_leave_clean_v2_fixture_unflagged(self, stored_source):
        db, _source, job = stored_source
        seed_metrics(db)
        norm_rows: list[NormalizedPoint] = []
        for metric_name, metric_code in (
            ("DO (%)", "do"),
            ("pH", "ph"),
            ("Temperature (C)", "temperature"),
            ("Glucose (g/L)", "glucose"),
        ):
            mt = _catalog_metric(db, metric_code)
            norm_rows.extend(
                _load_fixture_normalized_rows("run_1001_clean.csv", metric_name, mt.id)
            )

        IngestionPipeline(db)._step_validate(job, norm_rows)

        assert len(norm_rows) == 602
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
        raw = ParsedPoint(
            job_id=uuid4(),
            data_source_id=uuid4(),
            acquisition_id=uuid4(),
            acquisition_source_segment_id=uuid4(),
            row_index=0,
            column_name="Temperature (°F)",
            time_raw="1",
            time_hours=1.0,
            ts_utc=None,
            value_raw="68",
            value_numeric=68.0,
            value_condition=ValueCondition.FINITE,
            unit_raw="°F",
            raw_metadata={"time_source": time_source},
        )

        pipeline = IngestionPipeline(Session())
        conversions = {}
        resolver = UnitResolver([celsius, fahrenheit])
        normalized = pipeline._normalize_raw_measurement(
            raw,
            mapping,
            measurement_type,
            "UTC",
            resolver,
            conversions,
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
        raw.value_numeric = 98.6
        following = pipeline._normalize_raw_measurement(
            raw, mapping, measurement_type, "UTC", resolver, conversions
        )
        assert following.value_numeric == 37.0
        assert following.norm_metadata == normalized.norm_metadata
        assert following.norm_metadata is not normalized.norm_metadata

    @pytest.mark.parametrize("default", ["none", "dangling"])
    def test_a_metric_without_a_catalogue_unit_keeps_the_source_unit(self, default):
        grams = Unit(id=uuid4(), symbol="g/L", name="g/L", unit_type="concentration")
        milligrams = Unit(
            id=uuid4(),
            symbol="mg/L",
            name="mg/L",
            unit_type="concentration",
            base_unit_id=grams.id,
        )
        milligrams.set_conversion_factor(Fraction(1, 1000))
        milligrams.base_unit = grams
        missing = uuid4()
        measurement_type = MeasurementType(
            id=uuid4(),
            code="lysozyme_conc",
            name="Lysozyme",
            default_unit_id=missing if default == "dangling" else None,
            current_version=1,
        )
        mapping = MetricMapping(
            id=uuid4(),
            data_source_id=uuid4(),
            column_name="Lysozyme (mg/L)",
            measurement_type_id=measurement_type.id,
            unit_id=milligrams.id,
            unit_resolution="resolved",
            unit_symbol_raw="mg/L",
        )
        raw = ParsedPoint(
            job_id=uuid4(),
            data_source_id=uuid4(),
            acquisition_id=uuid4(),
            acquisition_source_segment_id=uuid4(),
            row_index=0,
            column_name="Lysozyme (mg/L)",
            time_raw="1",
            time_hours=1.0,
            ts_utc=None,
            value_raw="250",
            value_numeric=250.0,
            value_condition=ValueCondition.FINITE,
            unit_raw="mg/L",
            raw_metadata={},
        )

        normalized = IngestionPipeline(Session())._normalize_raw_measurement(
            raw, mapping, measurement_type, "UTC", UnitResolver([grams, milligrams]), {}
        )

        assert (normalized.unit_id, normalized.original_unit_id) == (milligrams.id, milligrams.id)
        assert normalized.value_numeric == 250.0
        if default == "none":
            assert (normalized.quality, normalized.norm_metadata) == ("good", None)
        else:
            assert normalized.quality == "suspect"
            assert normalized.norm_metadata["unit_normalized"] is False
            assert str(missing) in normalized.norm_metadata["unit_normalization_error"]


@pytest.mark.integration
def test_curate_stores_the_frozen_metric_version_and_each_points_quality(stored_source):
    db, source, job = stored_source
    metric = db.scalars(select(MeasurementType).where(MeasurementType.code == "od_600")).one()
    unit = db.scalars(select(Unit).where(Unit.symbol == "AU")).one()
    segment = ensure_source_segment(
        db,
        source,
        channel_key="OD 600",
        channel_kind="parser_column",
        coordinate_frame="source_relative",
    )
    flag = {
        "rule": "above_range",
        "severity": "warn",
        "message": "Value exceeds the configured maximum",
        "params": {"value": 5.0, "max": 4.0},
    }
    frozen_version = metric.current_version + 3
    points = [
        _make_norm_point(
            job_id=job.id,
            data_source_id=source.id,
            acquisition_id=segment.acquisition_id,
            acquisition_source_segment_id=segment.id,
            row_index=row_index,
            measurement_type_id=metric.id,
            measurement_type_version=frozen_version,
            time_hours=float(row_index),
            unit_id=unit.id,
            original_unit_id=unit.id,
            unit_resolution="resolved",
            value_numeric=value,
            original_value=value,
            quality=quality,
            validation_flags=flags,
        )
        for row_index, (value, quality, flags) in enumerate(
            [(1.0, "good", None), (5.0, "suspect", [flag])]
        )
    ]

    IngestionPipeline(db)._step_curate(
        job, str(source.run_id), "UTC", str(source.id), source.workspace_id, points
    )

    channel = db.scalars(
        select(MeasurementChannel).where(MeasurementChannel.ingestion_job_id == job.id)
    ).one()
    assert (channel.run_id, channel.measurement_type_version, channel.unit_symbol) == (
        source.run_id,
        frozen_version,
        "AU",
    )
    assert [CHANNEL_QUALITY_CODES[code] for code in channel.quality] == ["good", "suspect"]
    assert channel.flag_detail == {"1": [flag]}
    assert job.step_details["curate"]["rows_curated"] == 2


class TestStepDetails:
    def test_record_step_omits_memory_when_timing_is_disabled(self, monkeypatch):
        pipeline = IngestionPipeline(Session())
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

        def memory():
            raise AssertionError("disabled ingestion must not sample RSS")

        monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "false")
        monkeypatch.setattr("app.services.ingestion_pipeline.process_memory_bytes", memory)
        monkeypatch.setattr("app.services.ingestion_pipeline.time.monotonic", lambda: 12.5)

        pipeline._record_step(job, "parse", 10.0, {"rows_parsed": 3})

        assert job.step_details == {
            "parse": {"rows_parsed": 3, "elapsed_seconds": 2.5},
        }

    def test_record_step_includes_memory_when_timing_is_enabled(self, monkeypatch):
        pipeline = IngestionPipeline(Session())
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})
        memory = {
            "process_rss_bytes": 1024,
            "process_rss_source": "proc_self_statm_pages",
            "process_rss_high_water_bytes": 2048,
            "process_rss_high_water_source": "getrusage_kib",
        }
        monkeypatch.setenv("PERFORMANCE_TIMING_ENABLED", "true")
        monkeypatch.setattr("app.services.ingestion_pipeline.process_memory_bytes", lambda: memory)
        monkeypatch.setattr("app.services.ingestion_pipeline.time.monotonic", lambda: 12.5)

        pipeline._record_step(job, "parse", 10.0, {"rows_parsed": 3})

        assert job.step_details == {
            "parse": {"rows_parsed": 3, "elapsed_seconds": 2.5, **memory},
        }


class TestFailStep:
    def test_fail_step_records_error(self):
        pipeline = IngestionPipeline(Session())
        job = IngestionJob(id=uuid4(), data_source_id=uuid4(), status="running", step_details={})

        pipeline._fail_step(job, "parse", "File corrupted")

        assert "parse" in job.error_message
        assert job.error_detail["step"] == "parse"
        assert job.error_detail["message"] == "File corrupted"


def _failure_audit(db, job):
    return db.scalars(
        select(AuditLog).where(
            AuditLog.target_id == str(job.id), AuditLog.action == AuditAction.UPDATE
        )
    ).all()


@pytest.mark.core
@pytest.mark.integration
@pytest.mark.parametrize("outcome", ["completed", "failed"])
def test_a_finished_job_is_audited_in_its_worker_snapshot_workspace(stored_source, outcome):
    db, source, job = stored_source
    job.step_details = {**job.step_details, "assay_ingest": {"samples": 4}}
    pipeline = IngestionPipeline(db)
    snapshot = pipeline._job_audit_snapshot(job)
    ctx = AuditContext(actor_name="actor", source="worker")

    if outcome == "completed":
        pipeline._complete_job(job, ctx, snapshot)
    else:
        pipeline._handle_pipeline_failure(job, ctx, snapshot, RuntimeError("boom"))
    db.commit()

    db.expire_all()
    assert (job.status, job.error_message) == (outcome, None if outcome == "completed" else "boom")
    (event,) = _failure_audit(db, job)
    assert (event.workspace_id, event.before_json["status"], event.after_json["status"]) == (
        source.workspace_id,
        "running",
        outcome,
    )


@pytest.mark.core
@pytest.mark.integration
@pytest.mark.parametrize("strict", ["true", "false"])
def test_a_lost_failure_audit_stops_the_job_only_in_strict_mode(
    stored_source, rejecting_audit, monkeypatch, strict
):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUDIT_STRICT", strict)
    db, _source, job = stored_source
    pipeline = IngestionPipeline(db)
    ctx = AuditContext(actor_name="actor", source="test")
    snapshot = pipeline._job_audit_snapshot(job)

    if strict == "true":
        with pytest.raises(DBAPIError, match="forced audit failure"):
            pipeline._handle_pipeline_failure(job, ctx, snapshot, RuntimeError("boom"))
        db.rollback()
        return
    pipeline._handle_pipeline_failure(job, ctx, snapshot, RuntimeError("boom"))
    db.commit()

    db.expire_all()
    assert (job.status, job.error_message) == ("failed", "boom")
    assert _failure_audit(db, job) == []
    db.rollback()


@pytest.mark.core
@pytest.mark.integration
def test_a_failure_that_cannot_be_stored_is_raised_before_it_is_audited(stored_source):
    db, source, job = stored_source
    pipeline = IngestionPipeline(db)
    snapshot = pipeline._job_audit_snapshot(job)
    db.add(Run(workspace_id=source.workspace_id, name=None, status="completed"))

    with pytest.raises(IntegrityError):
        pipeline._handle_pipeline_failure(
            job, AuditContext(actor_name="actor", source="test"), snapshot, RuntimeError("boom")
        )

    db.rollback()
    assert _failure_audit(db, job) == []
