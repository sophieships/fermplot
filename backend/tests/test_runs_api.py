"""Tests for run-centric API endpoints and authentication."""

import os
import hashlib
import pytest
from unittest.mock import MagicMock, patch
from uuid import uuid4
from datetime import datetime, timezone

from fastapi import HTTPException

from app.core.auth import (
    AuthMode,
    get_auth_mode,
    verify_api_key,
    require_auth,
    get_current_actor,
)
from app.schemas.runs import (
    RunSummary,
    RunDetail,
    RunDataResponse,
    RunEventCreate,
    RunEventResponse,
)


class TestAuthMode:
    """Tests for AuthMode enum and get_auth_mode function."""

    def test_auth_mode_values(self):
        """Should have expected auth mode values."""
        assert AuthMode.API_KEY.value == "api_key"
        assert AuthMode.JWT.value == "jwt"
        assert AuthMode.DISABLED.value == "disabled"

    @patch.dict(os.environ, {"AUTH_MODE": "api_key", "ENV": "production"})
    def test_get_auth_mode_api_key(self):
        """Should return API_KEY mode in production."""
        mode = get_auth_mode()
        assert mode == AuthMode.API_KEY

    @patch.dict(os.environ, {"AUTH_MODE": "disabled", "ENV": "development"})
    def test_get_auth_mode_disabled_in_dev(self):
        """Should allow disabled mode in development."""
        mode = get_auth_mode()
        assert mode == AuthMode.DISABLED

    @patch.dict(os.environ, {"AUTH_MODE": "disabled", "ENV": "production"})
    def test_get_auth_mode_disabled_blocked_in_prod(self):
        """Should block disabled mode in production."""
        with pytest.raises(RuntimeError, match="AUTH_MODE=disabled only allowed"):
            get_auth_mode()

    @patch.dict(os.environ, {}, clear=True)
    def test_get_auth_mode_defaults(self):
        """Should default to api_key mode and production env."""
        # Remove env vars to test defaults
        os.environ.pop("AUTH_MODE", None)
        os.environ.pop("ENV", None)
        os.environ["DATABASE_URL"] = "postgresql+psycopg://test:test@localhost:5532/test"
        mode = get_auth_mode()
        assert mode == AuthMode.API_KEY


class TestApiKeyVerification:
    """Tests for API key verification."""

    def test_verify_api_key_valid(self):
        """Should verify valid API key against hash."""
        api_key = "test-secret-key-12345"
        api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()

        with patch.dict(os.environ, {"API_KEY_HASH": api_key_hash}):
            assert verify_api_key(api_key) is True

    def test_verify_api_key_invalid(self):
        """Should reject invalid API key."""
        api_key_hash = hashlib.sha256(b"correct-key").hexdigest()

        with patch.dict(os.environ, {"API_KEY_HASH": api_key_hash}):
            assert verify_api_key("wrong-key") is False

    def test_verify_api_key_empty(self):
        """Should reject empty API key."""
        with patch.dict(os.environ, {"API_KEY_HASH": "somehash"}):
            assert verify_api_key("") is False
            assert verify_api_key(None) is False

    def test_verify_api_key_no_hash_configured(self):
        """Should reject if no hash configured."""
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("API_KEY_HASH", None)
            os.environ["DATABASE_URL"] = "postgresql+psycopg://test:test@localhost:5532/test"
            assert verify_api_key("any-key") is False


class TestRunSchemas:
    """Tests for run-related Pydantic schemas."""

    def test_run_summary_creation(self):
        """Should create RunSummary with required fields."""
        run_id = uuid4()
        now = datetime.now(timezone.utc)
        summary = RunSummary(
            id=run_id,
            name="Test Run",
            status="completed",
            timezone="UTC",
            created_at=now,
            measurement_count=100,
        )
        assert summary.id == run_id
        assert summary.name == "Test Run"
        assert summary.measurement_count == 100

    def test_run_detail_creation(self):
        """Should create RunDetail with all fields."""
        run_id = uuid4()
        exp_id = uuid4()
        now = datetime.now(timezone.utc)
        detail = RunDetail(
            id=run_id,
            name="Detailed Run",
            experiment_id=exp_id,
            description="A test run",
            status="running",
            timezone="America/New_York",
            run_start_ts_utc=now,
            run_metadata={"key": "value"},
            created_at=now,
            measurement_count=50,
            data_sources=[],
            recent_events=[],
        )
        assert detail.experiment_id == exp_id
        assert detail.description == "A test run"
        assert detail.run_metadata["key"] == "value"

    def test_run_event_create_validation(self):
        """Should validate RunEventCreate fields."""
        now = datetime.now(timezone.utc)
        event = RunEventCreate(
            event_type="inoculation",
            event_ts_utc=now,
            description="Culture inoculated at 37C",
        )
        assert event.event_type == "inoculation"
        assert event.description == "Culture inoculated at 37C"

    def test_run_data_response_structure(self):
        """Should create RunDataResponse with time series data."""
        run_id = uuid4()
        response = RunDataResponse(
            run_id=run_id,
            run_name="Test Run",
            timezone="UTC",
            time_hours=[0.0, 1.0, 2.0],
            measurements={"OD600": [0.1, 0.5, 1.2]},
            point_count=3,
            truncated=False,
        )
        assert response.run_id == run_id
        assert len(response.time_hours) == 3
        assert "OD600" in response.measurements
        assert response.truncated is False


class TestRunEventTypes:
    """Tests for run event type validation."""

    def test_valid_event_types(self):
        """Should accept all valid event types."""
        valid_types = [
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
        now = datetime.now(timezone.utc)
        for event_type in valid_types:
            event = RunEventCreate(
                event_type=event_type,
                event_ts_utc=now,
            )
            assert event.event_type == event_type


class TestRateLimiting:
    """Tests for rate limiting configuration."""

    def test_rate_limit_env_parsing(self):
        """Should parse rate limit from environment."""
        from app.core.rate_limit import UPLOAD_LIMIT, DATA_LIMIT, WRITE_LIMIT

        # Default values
        assert "minute" in UPLOAD_LIMIT or "second" in UPLOAD_LIMIT
        assert "minute" in DATA_LIMIT or "second" in DATA_LIMIT
        assert "minute" in WRITE_LIMIT or "second" in WRITE_LIMIT


class TestMIMEValidation:
    """Tests for MIME type validation."""

    def test_allowed_mime_types(self):
        """Should allow expected MIME types for CSV."""
        from app.api.endpoints.upload import ALLOWED_MIME_TYPES

        assert "text/csv" in ALLOWED_MIME_TYPES
        assert "text/plain" in ALLOWED_MIME_TYPES
        assert "application/csv" in ALLOWED_MIME_TYPES

    def test_max_file_size(self):
        """Should have reasonable max file size."""
        from app.api.endpoints.upload import MAX_FILE_SIZE

        assert MAX_FILE_SIZE == 50 * 1024 * 1024  # 50MB
