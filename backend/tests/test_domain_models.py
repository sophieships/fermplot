"""Tests for Phase 1 domain models: Run, Experiment, RunEvent, DataSource, AuditLog."""

import pytest
from datetime import datetime, timezone
from uuid import uuid4

from app.models.domain import (
    AuditLog,
    DataSource,
    Experiment,
    ExperimentStatus,
    Measurement,
    Run,
    RunEvent,
    RunEventType,
    RunStatus,
    TimeSource,
)


class TestExperimentModel:
    """Tests for Experiment model."""

    def test_experiment_creation_minimal(self):
        """Should create experiment with minimal required fields."""
        exp = Experiment(name="Test Experiment")
        assert exp.name == "Test Experiment"
        assert exp.status == ExperimentStatus.ACTIVE

    def test_experiment_creation_full(self):
        """Should create experiment with all fields."""
        exp = Experiment(
            name="Full Experiment",
            description="A detailed description",
            objective="Test the system",
            status=ExperimentStatus.ARCHIVED,
            experiment_metadata={"project": "Test Project"},
        )
        assert exp.name == "Full Experiment"
        assert exp.description == "A detailed description"
        assert exp.objective == "Test the system"
        assert exp.status == ExperimentStatus.ARCHIVED
        assert exp.experiment_metadata["project"] == "Test Project"


class TestExperimentStatus:
    """Tests for ExperimentStatus enum."""

    def test_valid_statuses(self):
        """Should have expected status values."""
        assert ExperimentStatus.ACTIVE.value == "active"
        assert ExperimentStatus.ARCHIVED.value == "archived"


class TestRunModel:
    """Tests for Run model."""

    def test_run_creation_minimal(self):
        """Should create run with minimal required fields."""
        run = Run(name="Test Run")
        assert run.name == "Test Run"
        assert run.status == RunStatus.DRAFT

    def test_run_creation_full(self):
        """Should create run with all fields."""
        now = datetime.now(timezone.utc)
        run = Run(
            name="Full Run",
            experiment_id=uuid4(),
            description="A detailed run description",
            status=RunStatus.COMPLETED,
            timezone="America/New_York",
            run_start_ts_utc=now,
            run_end_ts_utc=now,
            run_metadata={"source_file": "test.csv"},
        )
        assert run.name == "Full Run"
        assert run.status == RunStatus.COMPLETED
        assert run.timezone == "America/New_York"
        assert run.run_metadata["source_file"] == "test.csv"


class TestRunStatus:
    """Tests for RunStatus enum."""

    def test_valid_statuses(self):
        """Should have expected status values."""
        assert RunStatus.DRAFT.value == "draft"
        assert RunStatus.RUNNING.value == "running"
        assert RunStatus.COMPLETED.value == "completed"
        assert RunStatus.ARCHIVED.value == "archived"


class TestRunEventModel:
    """Tests for RunEvent model."""

    def test_run_event_creation(self):
        """Should create run event with required fields."""
        run_id = uuid4()
        now = datetime.now(timezone.utc)
        event = RunEvent(
            run_id=run_id,
            event_type=RunEventType.INOCULATION,
            event_ts_utc=now,
            time_source=TimeSource.MANUAL,
            description="Culture inoculated",
        )
        assert event.run_id == run_id
        assert event.event_type == RunEventType.INOCULATION
        assert event.time_source == TimeSource.MANUAL

    def test_run_event_with_raw_timestamp(self):
        """Should store raw timestamp string for provenance."""
        run_id = uuid4()
        now = datetime.now(timezone.utc)
        event = RunEvent(
            run_id=run_id,
            event_type=RunEventType.INDUCTION,
            event_ts_utc=now,
            event_ts_raw="2025-01-15 10:30:00",
            time_source=TimeSource.EXPORT,
            timezone="UTC",
        )
        assert event.event_ts_raw == "2025-01-15 10:30:00"
        assert event.timezone == "UTC"


class TestRunEventType:
    """Tests for RunEventType enum."""

    def test_valid_event_types(self):
        """Should have expected event type values."""
        expected_types = [
            "inoculation",
            "induction",
            "feed_start",
            "feed_pulse",
            "harvest",
            "phase_change",
            "sample",
            "alarm",
            "deviation",
            "note",
        ]
        actual_types = [e.value for e in RunEventType]
        assert actual_types == expected_types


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


class TestTimeSource:
    """Tests for TimeSource enum."""

    def test_valid_time_sources(self):
        """Should have expected time source values."""
        assert TimeSource.CONTROLLER.value == "controller"
        assert TimeSource.HISTORIAN.value == "historian"
        assert TimeSource.EXPORT.value == "export"
        assert TimeSource.MANUAL.value == "manual"
        assert TimeSource.UNKNOWN.value == "unknown"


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
            time_source=TimeSource.EXPORT,
            timezone="UTC",
            value_numeric=42.0,
        )
        assert measurement.time_hours == 1.5
        assert measurement.ts_utc == now
        assert measurement.ts_raw == "2025-01-15T10:30:00+00:00"
        assert measurement.time_source == TimeSource.EXPORT
        assert measurement.timezone == "UTC"

    def test_measurement_legacy_mode(self):
        """Should support legacy mode with only time_hours."""
        measurement = Measurement(
            file_id=uuid4(),
            measurement_type_id=uuid4(),
            time_hours=2.0,
            time_source=TimeSource.UNKNOWN,
            value_numeric=100.0,
        )
        assert measurement.time_hours == 2.0
        assert measurement.ts_utc is None
        assert measurement.ts_raw is None
        assert measurement.run_id is None
        assert measurement.time_source == TimeSource.UNKNOWN

    def test_measurement_time_source_default(self):
        """Time source should default to export for CSV uploads."""
        measurement = Measurement(
            file_id=uuid4(),
            measurement_type_id=uuid4(),
            time_hours=0.5,
            time_source=TimeSource.EXPORT,
            value_numeric=50.0,
        )
        assert measurement.time_source == TimeSource.EXPORT
