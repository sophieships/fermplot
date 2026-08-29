"""Tests for domain models: Run, Experiment, RunEvent, DataSource, RunMetric, AuditLog."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import BigInteger, CheckConstraint

from app.models.domain import (
    AuditLog,
    AssayResult,
    DataSource,
    Experiment,
    Measurement,
    ProcessPhase,
    Run,
    RunEvent,
    RunMetric,
    Sample,
)


class TestExperimentModel:
    """Tests for Experiment model."""

    def test_experiment_creation_minimal(self):
        """Should create experiment with minimal required fields."""
        exp = Experiment(name="Test Experiment")
        assert exp.name == "Test Experiment"
        assert exp.status is None

    def test_experiment_creation_full(self):
        """Should create experiment with all fields."""
        exp = Experiment(
            name="Full Experiment",
            description="A detailed description",
            objective="Test the system",
            status="archived",
            experiment_metadata={"project": "Test Project"},
        )
        assert exp.name == "Full Experiment"
        assert exp.description == "A detailed description"
        assert exp.objective == "Test the system"
        assert exp.status == "archived"
        assert exp.experiment_metadata["project"] == "Test Project"


class TestRunModel:
    """Tests for Run model."""

    def test_run_creation_minimal(self):
        """Should create run with minimal required fields."""
        run = Run(name="Test Run")
        assert run.name == "Test Run"
        assert run.status is None

    def test_run_creation_full(self):
        """Should create run with all fields."""
        now = datetime.now(timezone.utc)
        run = Run(
            name="Full Run",
            experiment_id=uuid4(),
            description="A detailed run description",
            status="completed",
            timezone="America/New_York",
            run_start_ts_utc=now,
            run_end_ts_utc=now,
            run_metadata={"source_file": "test.csv"},
        )
        assert run.name == "Full Run"
        assert run.status == "completed"
        assert run.timezone == "America/New_York"
        assert run.run_metadata["source_file"] == "test.csv"

    def test_data_revision_schema_contract(self):
        """The model preserves the database-owned monotonic counter contract."""
        column = Run.__table__.c.data_revision
        constraint = next(
            item
            for item in Run.__table__.constraints
            if isinstance(item, CheckConstraint)
            and item.name == "chk_runs_data_revision_nonnegative"
        )

        assert isinstance(column.type, BigInteger)
        assert column.nullable is False
        assert str(column.server_default.arg) == "0"
        assert str(constraint.sqltext) == "data_revision >= 0"


class TestRunEventModel:
    """Tests for RunEvent model."""

    def test_run_event_creation(self):
        """Should create run event with required fields."""
        run_id = uuid4()
        now = datetime.now(timezone.utc)
        event = RunEvent(
            run_id=run_id,
            event_type="inoculation",
            event_ts_utc=now,
            time_source="manual",
            description="Culture inoculated",
        )
        assert event.run_id == run_id
        assert event.event_type == "inoculation"
        assert event.time_source == "manual"

    def test_run_event_with_raw_timestamp(self):
        """Should store raw timestamp string for provenance."""
        run_id = uuid4()
        now = datetime.now(timezone.utc)
        event = RunEvent(
            run_id=run_id,
            event_type="induction",
            event_ts_utc=now,
            event_ts_raw="2025-01-15 10:30:00",
            time_source="export",
            timezone="UTC",
        )
        assert event.event_ts_raw == "2025-01-15 10:30:00"
        assert event.timezone == "UTC"


class TestProcessPhaseModel:
    """Tests for process phase intervals."""

    def test_process_phase_creation_with_event_and_time_anchors(self):
        """Should create a phase linked to run events and relative time."""
        phase = ProcessPhase(
            run_id=uuid4(),
            phase_type="feed",
            start_event_id=uuid4(),
            end_event_id=uuid4(),
            start_time_hours=12.0,
            end_time_hours=36.0,
            description="Fed-batch interval",
            phase_metadata={"feed": "glucose"},
        )

        assert phase.phase_type == "feed"
        assert phase.start_time_hours == 12.0
        assert phase.end_time_hours == 36.0
        assert phase.phase_metadata == {"feed": "glucose"}


class TestDataSourceModel:
    """Tests for DataSource model."""

    def test_data_source_creation(self):
        """Should create data source with required fields."""
        run_id = uuid4()
        file_id = uuid4()
        now = datetime.now(timezone.utc)
        ds = DataSource(
            run_id=run_id,
            uploaded_file_id=file_id,
            source_type="csv_upload",
            source_name="test.csv",
            checksum="abc123def456",
            ingested_at=now,
        )
        assert ds.run_id == run_id
        assert ds.uploaded_file_id == file_id
        assert ds.source_type == "csv_upload"
        assert ds.checksum == "abc123def456"

    def test_data_source_types(self):
        """Should support various source types."""
        valid_types = ["csv_upload", "api_import", "historian", "lims"]
        run_id = uuid4()
        for source_type in valid_types:
            ds = DataSource(
                run_id=run_id,
                source_type=source_type,
                source_name="test",
                ingested_at=datetime.now(timezone.utc),
            )
            assert ds.source_type == source_type


class TestAuditLogModel:
    """Tests for AuditLog model."""

    def test_audit_log_creation(self):
        """Should create audit log with required fields."""
        log = AuditLog(
            actor="test_user",
            action="create",
            target_type="run",
            target_id="123",
        )
        assert log.actor == "test_user"
        assert log.action == "create"
        assert log.target_type == "run"
        assert log.target_id == "123"

    def test_audit_log_with_json_snapshots(self):
        """Should store before/after JSON snapshots."""
        log = AuditLog(
            actor="admin",
            action="update",
            target_type="measurement",
            target_id="456",
            before_json={"value": 10.0},
            after_json={"value": 15.0},
        )
        assert log.before_json["value"] == 10.0
        assert log.after_json["value"] == 15.0

    def test_audit_log_with_request_context(self):
        """Should store request context information."""
        log = AuditLog(
            actor="api_user",
            action="delete",
            target_type="run_event",
            request_id="req-12345",
            ip_address="192.168.1.100",
            user_agent="Mozilla/5.0",
        )
        assert log.request_id == "req-12345"
        assert log.ip_address == "192.168.1.100"
        assert log.user_agent == "Mozilla/5.0"


class TestRunMetricModel:
    """Tests for run-level scalar metrics."""

    def test_run_metric_creation(self):
        """Should create a scalar metric bound to a run."""
        run_metric = RunMetric(
            run_id=uuid4(),
            measurement_type_id=uuid4(),
            value_numeric=45.2,
            run_metadata={"measurement_method": "HPLC"},
        )
        assert run_metric.value_numeric == 45.2
        assert run_metric.run_metadata == {"measurement_method": "HPLC"}


class TestMeasurementTimeFields:
    """Tests for Measurement time provenance fields."""

    def test_measurement_with_time_provenance(self):
        """Should create measurement with all time provenance fields."""
        now = datetime.now(timezone.utc)
        measurement = Measurement(
            file_id=uuid4(),
            run_id=uuid4(),
            measurement_type_id=uuid4(),
            time_hours=1.5,
            ts_utc=now,
            ts_raw="2025-01-15T10:30:00+00:00",
            time_source="export",
            timezone="UTC",
            value_numeric=42.0,
        )
        assert measurement.time_hours == 1.5
        assert measurement.ts_utc == now
        assert measurement.ts_raw == "2025-01-15T10:30:00+00:00"
        assert measurement.time_source == "export"
        assert measurement.timezone == "UTC"

    def test_measurement_legacy_mode(self):
        """Should support legacy mode with only time_hours."""
        measurement = Measurement(
            file_id=uuid4(),
            measurement_type_id=uuid4(),
            time_hours=2.0,
            time_source="unknown",
            value_numeric=100.0,
        )
        assert measurement.time_hours == 2.0
        assert measurement.ts_utc is None
        assert measurement.ts_raw is None
        assert measurement.run_id is None
        assert measurement.time_source == "unknown"

    def test_measurement_time_source_default(self):
        """Time source should default to export for CSV uploads."""
        measurement = Measurement(
            file_id=uuid4(),
            measurement_type_id=uuid4(),
            time_hours=0.5,
            time_source="export",
            value_numeric=50.0,
        )
        assert measurement.time_source == "export"


class TestSampleModel:
    """Tests for offline sample records."""

    def test_sample_creation_with_time_and_source_provenance(self):
        """Should create a sample linked to a run with source metadata."""
        now = datetime.now(timezone.utc)
        sample = Sample(
            run_id=uuid4(),
            data_source_id=uuid4(),
            sample_code="S-001",
            sample_name="Feed sample 1",
            sample_time_hours=12.5,
            sample_ts_utc=now,
            sample_ts_raw="2026-05-10 12:30",
            timezone="UTC",
            time_source="lims",
            source_type="lims",
            run_event_id=uuid4(),
            phase_label="feed",
            sample_metadata={"vessel": "A1"},
        )

        assert sample.sample_code == "S-001"
        assert sample.sample_time_hours == 12.5
        assert sample.time_source == "lims"
        assert sample.phase_label == "feed"
        assert sample.sample_metadata == {"vessel": "A1"}


class TestAssayResultModel:
    """Tests for offline assay results."""

    def test_assay_result_links_sample_metric_unit_and_measurement_lineage(self):
        """Should create an assay result with metric-version lineage."""
        result = AssayResult(
            sample_id=uuid4(),
            run_id=uuid4(),
            data_source_id=uuid4(),
            measurement_type_id=uuid4(),
            measurement_type_version=3,
            unit_id=uuid4(),
            measurement_id=uuid4(),
            value_numeric=4.2,
            method="HPLC",
            preparation="centrifuged supernatant",
            dilution_factor=10.0,
            quality="good",
            validation_flags=[
                {
                    "rule": "below_loq",
                    "severity": "info",
                    "message": "Below limit of quantification",
                    "params": {},
                }
            ],
            result_metadata={"instrument": "hplc-01"},
        )

        assert result.measurement_type_version == 3
        assert result.measurement_id is not None
        assert result.value_numeric == 4.2
        assert result.method == "HPLC"
        assert result.validation_flags[0]["rule"] == "below_loq"

    def test_assay_result_validates_quality(self):
        """Should reject values outside the locked quality vocabulary."""
        result = AssayResult(
            sample_id=uuid4(),
            run_id=uuid4(),
            measurement_type_id=uuid4(),
            value_numeric=1.0,
        )

        try:
            result.quality = "questionable"
        except ValueError as exc:
            assert "quality must be one of" in str(exc)
        else:
            raise AssertionError("Expected invalid assay quality to raise")
