"""Tests for run-centric API endpoints and authentication."""

import inspect
import os
import hashlib
import math
import pytest
from types import SimpleNamespace
from typing import get_args
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid5, NAMESPACE_URL, uuid4
from datetime import datetime, timezone
from fastapi import HTTPException, Response
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import inspect as sqlalchemy_inspect
from sqlalchemy.dialects import postgresql
from starlette.requests import Request

from app.core import performance
from app.core.auth import (
    AuthMode,
    require_auth,
    get_auth_mode,
    _verify_api_key,
)
from app.core.measurement_identity import measurement_metric_identity
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.db.database import get_db, get_scientific_db
from app.main import app
from app.models.domain import AuditAction, Measurement, Run
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.runs import (
    RunComparisonAlignment,
    RunSortField,
    RunComparisonRequest,
    RunComparisonSeries,
    RunDataResponse,
    RunDataVariable,
    RunDetail,
    RunEventCreate,
    ProcessPhaseCreate,
    ProcessPhaseUpdate,
    RunSummary,
    RunSummarySparkline,
    RunUpdate,
)
from app.api.endpoints.runs import archive_run, get_run, update_run
from app.services.downsample import downsample_series
from app.services.run_data_revisions import RunDataRevision
from app.services.run_data_revisions import parse_data_revision_wire
from app.services.retained_measurements import (
    RetainedMeasurementResult,
    RetainedMeasurementRow,
    RetainedSeriesMetadata,
)


from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView


def _test_acquisition(run_id):
    return AcquisitionRead(
        id=uuid5(NAMESPACE_URL, str(run_id)),
        run_id=uuid5(NAMESPACE_URL, "run:" + str(run_id)),
        source_kind="timeseries",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "absolute_utc"},
    )


def _test_descriptor(run_id="run-1", variable="OD600", frame="run_relative", unit="AU"):
    return SeriesDescriptor(
        acquisition=_test_acquisition(run_id),
        metric_id=uuid5(NAMESPACE_URL, variable),
        metric_version=1,
        unit_id=None,
        unit_symbol=unit,
        method=None,
        basis=None,
        catalog_fingerprint="a" * 64,
        view=SeriesView(frame=frame),
    )


RUN_A_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
RUN_B_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
RUN_MISSING_ID = "cccccccc-cccc-cccc-cccc-cccccccccccc"


def make_mock_request():
    """Create a mock Request object for testing rate-limited endpoints."""
    return MagicMock(spec=Request)


def _run_data_variable(**fields) -> RunDataVariable:
    times = fields.get("times", [])
    return RunDataVariable(
        descriptor=_test_descriptor(
            variable=fields.get("variable_name", "OD600"), unit=fields.get("unit")
        ),
        observation_origins=[
            {"kind": "manual_entry", "entry_id": uuid5(NAMESPACE_URL, str(index))}
            for index in range(len(times))
        ],
        median_interval_hours=None,
        gap_after=[False] * len(times),
        qualities=fields.pop("qualities", ["good"] * len(times)),
        **fields,
    )


def _run_data_response(**fields) -> RunDataResponse:
    return RunDataResponse(
        series_representation="acquisition-v1",
        catalog_fingerprint="a" * 64,
        metric_definitions=[],
        samples=[],
        assay_results=[],
        events=[],
        phases=[],
        sample_total=0,
        assay_result_total=0,
        quality_filter=fields.pop("quality_filter", list(DEFAULT_QUALITY_FILTER)),
        **fields,
    )


def _run_comparison_series(**fields) -> RunComparisonSeries:
    points = fields.get("points", [])
    for index, point in enumerate(points):
        point.setdefault(
            "observation_origin",
            {"kind": "manual_entry", "entry_id": uuid5(NAMESPACE_URL, str(index))},
        )
    return RunComparisonSeries(
        descriptor=_test_descriptor(
            run_id=fields.get("run_id", "run-1"),
            variable=fields.get("variable_name", "OD600"),
            frame=fields.get("frame", "run_relative"),
            unit=fields.get("unit"),
        ),
        median_interval_hours=None,
        gap_after=[False] * len(points),
        frame=fields.pop("frame", "run_relative"),
        **fields,
    )


class TestAuthMode:
    """Tests for AuthMode enum and get_auth_mode function."""

    def test_auth_mode_values(self):
        assert AuthMode.API_KEY.value == "api_key"
        assert AuthMode.JWT.value == "jwt"
        assert AuthMode.DISABLED.value == "disabled"

    @patch.dict(os.environ, {"AUTH_MODE": "api_key", "ENV": "production"})
    def test_get_auth_mode_api_key(self):
        mode = get_auth_mode()
        assert mode == AuthMode.API_KEY

    @patch.dict(os.environ, {"AUTH_MODE": "disabled", "ENV": "development"})
    def test_get_auth_mode_disabled_in_dev(self):
        mode = get_auth_mode()
        assert mode == AuthMode.DISABLED

    @patch.dict(os.environ, {"AUTH_MODE": "disabled", "ENV": "production"})
    def test_get_auth_mode_disabled_blocked_in_prod(self):
        with pytest.raises(RuntimeError, match="AUTH_MODE=disabled only allowed"):
            get_auth_mode()

    @patch.dict(os.environ, {"AUTH_MODE": "not-a-mode", "ENV": "production"})
    def test_get_auth_mode_invalid_value(self):
        with pytest.raises(
            RuntimeError,
            match="Invalid AUTH_MODE='not-a-mode'. Valid values: api_key, jwt, disabled.",
        ):
            get_auth_mode()

    @patch.dict(os.environ, {}, clear=True)
    def test_get_auth_mode_defaults(self):
        os.environ.pop("AUTH_MODE", None)
        os.environ.pop("ENV", None)
        os.environ["DATABASE_URL"] = "postgresql+psycopg://test:test@localhost:5532/test"
        mode = get_auth_mode()
        assert mode == AuthMode.API_KEY


class TestApiKeyVerification:
    """Tests for API key verification."""

    def test_verify_api_key_valid(self):
        api_key = "test-secret-key-12345"
        api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()

        with patch.dict(os.environ, {"API_KEY_HASH": api_key_hash}):
            assert _verify_api_key(api_key) is True

    def test_verify_api_key_invalid(self):
        api_key_hash = hashlib.sha256(b"correct-key").hexdigest()

        with patch.dict(os.environ, {"API_KEY_HASH": api_key_hash}):
            assert _verify_api_key("wrong-key") is False

    def test_verify_api_key_empty(self):
        with patch.dict(os.environ, {"API_KEY_HASH": "somehash"}):
            assert _verify_api_key("") is False

    def test_verify_api_key_no_hash_configured(self):
        with patch.dict(os.environ, {}, clear=True):
            os.environ.pop("API_KEY_HASH", None)
            os.environ["DATABASE_URL"] = "postgresql+psycopg://test:test@localhost:5532/test"
            assert _verify_api_key("any-key") is False

    def test_verify_api_key_no_hash_configured_logs_error(self):
        with (
            patch.dict(os.environ, {"AUTH_MODE": "api_key"}, clear=True),
            patch("app.core.auth.logger.error") as mock_log_error,
        ):
            os.environ["DATABASE_URL"] = "postgresql+psycopg://test:test@localhost:5532/test"
            assert _verify_api_key("any-key") is False

        mock_log_error.assert_called_once_with(
            "API_KEY_HASH is not configured while AUTH_MODE=api_key; "
            "rejecting API key authentication"
        )


class TestRunSchemas:
    """Tests for run-related Pydantic schemas."""

    def test_run_summary_creation(self):
        run_id = uuid4()
        now = datetime.now(timezone.utc)
        summary = RunSummary(
            id=str(run_id),
            name="Test Run",
            status="completed",
            data_revision=0,
            timezone="UTC",
            created_at=now,
        )
        assert summary.id == str(run_id)
        assert summary.name == "Test Run"

    def test_run_detail_creation(self):
        run_id = uuid4()
        exp_id = uuid4()
        now = datetime.now(timezone.utc)
        detail = RunDetail(
            catalog_fingerprint="a" * 64,
            id=str(run_id),
            name="Detailed Run",
            experiment_id=str(exp_id),
            description="A test run",
            status="running",
            data_revision=0,
            timezone="America/New_York",
            run_start_ts_utc=now,
            metadata={"key": "value"},
            created_at=now,
            updated_at=now,
        )
        assert detail.experiment_id == str(exp_id)
        assert detail.description == "A test run"
        assert detail.run_metadata["key"] == "value"

    def test_run_update_trims_name_and_keeps_unset_fields_unset(self):
        update = RunUpdate(name="  Renamed Run  ")

        assert update.name == "Renamed Run"
        assert update.model_fields_set == {"name"}

    def test_run_update_accepts_an_explicit_null_description(self):
        update = RunUpdate.model_validate({"description": None})

        assert update.description is None
        assert update.model_fields_set == {"description"}

    def test_run_update_rejects_an_empty_body(self):
        with pytest.raises(ValidationError, match="at least one run field"):
            RunUpdate.model_validate({})

    @pytest.mark.parametrize("name", ["", "   ", None])
    def test_run_update_rejects_a_blank_or_null_name(self, name):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"name": name})

    def test_run_update_accepts_a_name_at_the_column_width(self):
        assert len(RunUpdate(name="x" * 255).name) == 255

    def test_run_update_rejects_an_unknown_field(self):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            RunUpdate.model_validate({"name": "Renamed", "statuss": "completed"})

    def test_run_update_rejects_a_body_supplied_owner(self):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            RunUpdate.model_validate({"name": "Renamed", "workspace_id": str(uuid4())})

    def test_run_update_fields_all_map_to_run_columns(self):
        mapped = set(sqlalchemy_inspect(Run).attrs.keys())

        assert set(RunUpdate.model_fields) <= mapped

    def test_run_update_rejects_a_name_over_the_column_width(self):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"name": "x" * 256})

    @pytest.mark.parametrize("status", ["not-a-status", None])
    def test_run_update_rejects_an_unknown_or_null_status(self, status):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"status": status})

    def test_run_update_rejects_archiving_through_patch(self):
        with pytest.raises(ValidationError):
            RunUpdate.model_validate({"status": "archived"})

    def test_run_update_accepts_a_restore_status(self):
        assert RunUpdate(status="completed").status == "completed"

    def test_run_event_create_validation(self):
        now = datetime.now(timezone.utc)
        event = RunEventCreate(
            event_type="inoculation",
            event_ts_utc=now,
            description="Culture inoculated at 37C",
        )
        assert event.event_type == "inoculation"
        assert event.description == "Culture inoculated at 37C"

    def test_run_data_response_structure(self):
        run_id = uuid4()
        response = _run_data_response(
            run_id=str(run_id),
            run_name="Test Run",
            data_revision=0,
            unified_time=[0.0, 1.0, 2.0],
            variables=[
                _run_data_variable(
                    variable_name="OD600",
                    variable_display_name="OD600",
                    times=[0.0, 1.0, 2.0],
                    values=[0.1, 0.5, 1.2],
                    original_point_count=3,
                )
            ],
            metadata={"source_file": "test.csv"},
        )
        assert response.run_id == str(run_id)
        assert len(response.unified_time) == 3
        assert response.variables[0].variable_name == "OD600"
        assert response.variables[0].original_point_count == 3
        assert response.variables[0].downsampled is False
        assert response.downsampled is False
        assert response.downsample_method is None
        assert "metadata" not in response.model_dump()

    def test_run_data_response_flags_downsampled_variables(self):
        response = _run_data_response(
            run_id=str(uuid4()),
            run_name="Test Run",
            data_revision=0,
            unified_time=[0.0, 2.0],
            variables=[
                _run_data_variable(
                    variable_name="OD600",
                    variable_display_name="OD600",
                    times=[0.0, 2.0],
                    values=[0.1, 1.2],
                    original_point_count=5000,
                    downsampled=True,
                )
            ],
            downsampled=True,
            downsample_method="minmax",
        )

        assert response.downsampled is True
        assert response.downsample_method == "minmax"
        assert response.variables[0].original_point_count == 5000

    def test_run_data_variable_rejects_untruthful_downsample_flag(self):
        with pytest.raises(ValidationError, match="downsampled must reflect"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, 0.5],
                original_point_count=2,
                downsampled=True,
            )

    def test_run_data_variable_rejects_original_count_below_returned(self):
        with pytest.raises(ValidationError, match="original_point_count cannot be smaller"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, 0.5],
                original_point_count=1,
            )

    def test_run_data_response_requires_method_with_downsampled_flag(self):
        with pytest.raises(ValidationError, match="downsample_method is set"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0, 2.0],
                variables=[
                    _run_data_variable(
                        variable_name="OD600",
                        variable_display_name="OD600",
                        times=[0.0, 2.0],
                        values=[0.1, 1.2],
                        original_point_count=5000,
                        downsampled=True,
                    )
                ],
                downsampled=True,
            )

    def test_run_data_variable_rejects_mismatched_series_lengths(self):
        with pytest.raises(ValidationError, match="times and values"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1],
                original_point_count=2,
            )

    def test_run_data_variable_rejects_unsorted_times(self):
        with pytest.raises(ValidationError, match="times must be sorted"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[1.0, 0.0],
                values=[0.5, 0.1],
                original_point_count=2,
            )

    @pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
    def test_run_data_variable_rejects_non_finite_values(self, bad):
        """Starlette's `allow_nan=False` turns an infinity at the encoder into a bare 500 (#649)."""
        with pytest.raises(ValidationError, match="finite"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, bad],
                original_point_count=2,
            )

    @pytest.mark.parametrize("bad", [float("inf"), float("-inf"), float("nan")])
    def test_run_data_variable_rejects_non_finite_times(self, bad):
        with pytest.raises(ValidationError, match="finite"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, bad],
                values=[0.1, 0.5],
                original_point_count=2,
            )

    def test_run_data_response_rejects_non_finite_unified_time(self):
        with pytest.raises(ValidationError, match="finite"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0, float("inf")],
                variables=[],
            )

    @pytest.mark.parametrize("bad", [float("inf"), float("nan")])
    def test_run_summary_sparkline_rejects_non_finite_points(self, bad):
        with pytest.raises(ValidationError, match="finite"):
            RunSummarySparkline(times=[0.0, 1.0], values=[0.1, bad], original_point_count=2)

    def test_run_data_response_rejects_variable_times_outside_unified_time(self):
        with pytest.raises(ValidationError, match="OD600 times"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0, 1.0],
                variables=[
                    _run_data_variable(
                        variable_name="OD600",
                        variable_display_name="OD600",
                        times=[0.0, 2.0],
                        values=[0.1, 0.8],
                        original_point_count=2,
                    )
                ],
            )

    def test_run_data_response_rejects_unsorted_or_duplicate_unified_time(self):
        for unified_time in ([1.0, 0.0], [0.0, 0.0]):
            with pytest.raises(ValidationError, match="unified_time"):
                _run_data_response(
                    run_id=str(uuid4()),
                    run_name="Test Run",
                    data_revision=0,
                    unified_time=unified_time,
                    variables=[],
                )

    def test_run_comparison_request_normalizes_ids_metrics_and_quality(self):
        request = RunComparisonRequest(
            series_representation="acquisition-v1",
            run_ids=[f" {RUN_A_ID.upper()} ", RUN_B_ID],
            metrics=["OD600", " pH ", "OD600"],
            quality=["good", "suspect", "good"],
            event_anchor=" inoculation ",
            phase_filter=" Production ",
            requested_unit=" g/L ",
        )

        assert request.run_ids == [RUN_A_ID, RUN_B_ID]
        assert request.metrics == ["OD600", "pH"]
        assert request.quality == ["good", "suspect"]
        assert request.event_anchor == "inoculation"
        assert request.phase_filter == "production"
        assert request.requested_unit == "g/L"

    def test_run_comparison_request_rejects_an_empty_quality_list(self):
        with pytest.raises(ValidationError, match="quality must include at least one value"):
            RunComparisonRequest(
                series_representation="acquisition-v1", run_ids=[RUN_A_ID], quality=[]
            )

    def test_run_data_variable_rejects_qualities_not_paired_with_times(self):
        with pytest.raises(ValidationError, match="times and qualities"):
            _run_data_variable(
                variable_name="OD600",
                variable_display_name="OD600",
                times=[0.0, 1.0],
                values=[0.1, 0.5],
                qualities=["good"],
                original_point_count=2,
            )

    def test_run_data_response_rejects_an_empty_quality_filter(self):
        with pytest.raises(ValidationError, match="quality_filter must name at least one"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[],
                variables=[],
                quality_filter=[],
            )

    def test_run_data_response_rejects_a_quality_the_filter_excludes(self):
        with pytest.raises(ValidationError, match="OD600 carries qualities outside"):
            _run_data_response(
                run_id=str(uuid4()),
                run_name="Test Run",
                data_revision=0,
                unified_time=[0.0],
                variables=[
                    _run_data_variable(
                        variable_name="OD600",
                        variable_display_name="OD600",
                        times=[0.0],
                        values=[0.1],
                        qualities=["bad"],
                        original_point_count=1,
                    )
                ],
            )

    def test_run_comparison_request_deduplicates_ids(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
        request = RunComparisonRequest(
            series_representation="acquisition-v1", run_ids=[RUN_A_ID, RUN_A_ID]
        )

        assert request.run_ids == [RUN_A_ID]

    def test_run_comparison_request_rejects_enforced_duplicate_ids(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")

        with pytest.raises(ValueError, match="must not contain duplicates"):
            RunComparisonRequest(
                series_representation="acquisition-v1", run_ids=[RUN_A_ID, RUN_A_ID]
            )

    def test_run_comparison_request_rejects_invalid_run_id(self):
        with pytest.raises(ValidationError, match="invalid UUID"):
            RunComparisonRequest(series_representation="acquisition-v1", run_ids=["run-a"])

    @pytest.mark.acceptance
    def test_run_comparison_request_rejects_thirteenth_run(self):
        run_ids = [f"00000000-0000-4000-8000-{index:012d}" for index in range(13)]

        with pytest.raises(ValidationError, match="at most 12"):
            RunComparisonRequest(series_representation="acquisition-v1", run_ids=run_ids)

    @pytest.mark.parametrize("seed", [-(2**63) - 1, 2**63])
    def test_run_summary_rejects_seed_outside_signed_bigint(self, seed):
        with pytest.raises(ValidationError, match="seed"):
            RunSummary(
                id=RUN_A_ID,
                name="Run A",
                status="completed",
                data_revision=0,
                created_at=datetime.now(timezone.utc),
                seed=seed,
            )

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("program", ""),
            ("scale_l", float("inf")),
            ("scale_l", float("nan")),
            ("tags", [""]),
        ],
    )
    def test_run_summary_rejects_invalid_discovery_values(self, field, value):
        with pytest.raises(ValidationError, match=field):
            RunSummary(
                id=RUN_A_ID,
                name="Run A",
                status="completed",
                data_revision=0,
                created_at=datetime.now(timezone.utc),
                **{field: value},
            )

    def test_run_comparison_request_rejects_empty_metric_filter(self):
        with pytest.raises(ValidationError, match="metrics must include"):
            RunComparisonRequest(
                series_representation="acquisition-v1", run_ids=[RUN_A_ID], metrics=[" ", ""]
            )

    def test_run_comparison_request_rejects_empty_context_fields(self):
        with pytest.raises(ValidationError, match="comparison context fields"):
            RunComparisonRequest(
                series_representation="acquisition-v1", run_ids=[RUN_A_ID], event_anchor=" "
            )

    def test_run_comparison_alignment_rejects_inconsistent_x_field(self):
        with pytest.raises(ValidationError, match="x_field"):
            RunComparisonAlignment(mode="relative", x_field="ts_utc")

    def test_run_comparison_series_validates_point_count_and_sorting(self):
        with pytest.raises(ValidationError, match="point_count"):
            _run_comparison_series(
                run_id=RUN_A_ID,
                variable_name="OD600",
                variable_display_name="OD600",
                points=[
                    {
                        "time_hours": 0.0,
                        "value": 0.5,
                        "quality": "good",
                    }
                ],
                point_count=2,
                original_point_count=2,
            )

        with pytest.raises(ValidationError, match="sorted"):
            _run_comparison_series(
                run_id=RUN_A_ID,
                variable_name="OD600",
                variable_display_name="OD600",
                points=[
                    {
                        "time_hours": 1.0,
                        "value": 0.8,
                        "quality": "good",
                    },
                    {
                        "time_hours": 0.0,
                        "value": 0.5,
                        "quality": "good",
                    },
                ],
                point_count=2,
                original_point_count=2,
            )

    def test_run_comparison_series_reports_pre_decimation_count(self):
        series = _run_comparison_series(
            run_id=RUN_A_ID,
            variable_name="OD600",
            variable_display_name="OD600",
            points=[{"time_hours": 0.0, "value": 0.5, "quality": "good"}],
            point_count=1,
            original_point_count=900,
            downsampled=True,
        )

        assert series.point_count == len(series.points)
        assert series.original_point_count == 900

        with pytest.raises(ValidationError, match="original_point_count cannot be smaller"):
            _run_comparison_series(
                run_id=RUN_A_ID,
                variable_name="OD600",
                variable_display_name="OD600",
                points=[{"time_hours": 0.0, "value": 0.5, "quality": "good"}],
                point_count=1,
                original_point_count=0,
            )


class TestRunEventTypes:
    """Tests for run event type validation."""

    def test_valid_event_types(self):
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
        from app.core.rate_limit import (
            AUTH_LIMIT,
            DATA_LIMIT,
            QUERY_LIMIT,
            UPLOAD_LIMIT,
            WRITE_LIMIT,
        )

        assert "minute" in UPLOAD_LIMIT or "second" in UPLOAD_LIMIT
        assert "minute" in DATA_LIMIT or "second" in DATA_LIMIT
        assert "minute" in WRITE_LIMIT or "second" in WRITE_LIMIT
        assert "minute" in AUTH_LIMIT or "second" in AUTH_LIMIT
        assert "minute" in QUERY_LIMIT or "second" in QUERY_LIMIT


class TestMIMEValidation:
    """Tests for MIME type validation."""

    def test_allowed_mime_types(self):
        pytest.importorskip("magic", exc_type=ImportError)
        from app.api.endpoints.upload import ALLOWED_MIME_TYPES

        assert "text/csv" in ALLOWED_MIME_TYPES
        assert "text/plain" in ALLOWED_MIME_TYPES
        assert "application/csv" in ALLOWED_MIME_TYPES

    def test_max_file_size(self):
        pytest.importorskip("magic", exc_type=ImportError)


class TestRunEndpointsWithMocks:
    """Tests for run endpoints using mocked database sessions."""

    @pytest.fixture(autouse=True)
    def _mock_retained_selector(self, monkeypatch: pytest.MonkeyPatch):
        """Make endpoint unit tests consume bounded seam results, not SQLAlchemy internals."""
        self._retained_source_rows = []
        monkeypatch.setattr("app.api.endpoints.runs.read_cohort_events", lambda db, run_ids: {})
        for module in ("app.api.endpoints.runs", "app.services.series_queries"):
            monkeypatch.setattr(f"{module}.scientific_catalog_fingerprint", lambda db: "a" * 64)
            monkeypatch.setattr(f"{module}.read_catalog_epoch", lambda db: 0)
        monkeypatch.setattr(
            "app.api.endpoints.runs.read_run_companions",
            lambda db, run_id, **kwargs: {
                "samples": [],
                "assay_results": [],
                "events": [],
                "phases": [],
                "sample_total": 0,
                "assay_result_total": 0,
            },
        )

        def select_for_test(db, _actor, *, run_ids, max_points, **_kwargs):
            # Existing query side effects put the old measurement query next in line.
            # Consume that test double so later aggregate-warning doubles keep their order.
            db.query()
            grouped: dict[tuple[str, str], list[tuple]] = {}
            metadata: dict[tuple[str, str], dict] = {}
            metadata_incomplete: dict[str, int] = {}
            for measurement, metric in self._retained_source_rows:
                run_id = str(run_ids[0]) if len(run_ids) == 1 else str(measurement.run_id)
                row_metadata = measurement.measurement_metadata or {}
                metric_code = getattr(metric, "code", None) if metric is not None else None
                variable_name = metric_code or row_metadata.get("variable_name")
                if not isinstance(variable_name, str) or not variable_name:
                    metadata_incomplete[run_id] = metadata_incomplete.get(run_id, 0) + 1
                    continue
                key = (run_id, variable_name)
                facts = metadata.setdefault(
                    key,
                    {
                        "units": set(),
                        "methods": set(),
                        "bases": set(),
                        "legacy": 0,
                        "missing_time": 0,
                        "non_numeric": 0,
                        "plottable": 0,
                    },
                )
                if not metric_code:
                    facts["legacy"] += 1
                if measurement.time_hours is None:
                    facts["missing_time"] += 1
                    continue
                value = measurement.value_numeric
                if value is None or (isinstance(value, float) and math.isnan(value)):
                    facts["non_numeric"] += 1
                    continue
                facts["plottable"] += 1
                unit = row_metadata.get("unit_symbol")
                if isinstance(unit, str) and unit:
                    facts["units"].add(unit)
                method = getattr(metric, "method", None) if metric is not None else None
                if isinstance(method, str) and method:
                    facts["methods"].add(method)
                basis = getattr(metric, "basis", None) if metric is not None else None
                if isinstance(basis, str) and basis:
                    facts["bases"].add(basis)
                grouped.setdefault(key, []).append((measurement, metric))

            retained_rows: list[RetainedMeasurementRow] = []
            for key, rows in sorted(grouped.items()):
                rows.sort(
                    key=lambda row: (
                        row[0].time_hours,
                        str(getattr(row[0], "id", "")),
                    )
                )
                positions = [float(index) for index in range(len(rows))]
                values = [row[0].value_numeric for row in rows]
                kept_positions, _, original_count = downsample_series(positions, values, max_points)
                for position in kept_positions:
                    measurement, metric = rows[int(position)]
                    identity = measurement_metric_identity((measurement, metric))
                    retained_rows.append(
                        RetainedMeasurementRow(
                            acquisition=_test_acquisition(key[0]),
                            measurement_type_id=uuid5(NAMESPACE_URL, key[1]),
                            measurement_type_version=1,
                            unit_id=None,
                            method=None,
                            basis=None,
                            ineligibility_reason=None,
                            observation_origin={
                                "kind": "manual_entry",
                                "entry_id": getattr(
                                    measurement,
                                    "id",
                                    uuid5(NAMESPACE_URL, str(measurement.time_hours)),
                                ),
                            },
                            missing_absolute_count=sum(item.ts_utc is None for item, _ in rows),
                            measurement_id=getattr(measurement, "id", None),
                            run_id=key[0],
                            variable_name=key[1],
                            variable_display_name=(identity.variable_display_name or key[1]),
                            unit=identity.unit,
                            time_hours=measurement.time_hours,
                            ts_utc=getattr(measurement, "ts_utc", None),
                            value_numeric=measurement.value_numeric,
                            quality=getattr(measurement, "quality", None),
                            original_point_count=original_count,
                        )
                    )

            series_metadata = tuple(
                RetainedSeriesMetadata(
                    run_id=run_id,
                    variable_name=variable_name,
                    acquisition=_test_acquisition(run_id),
                    measurement_type_id=uuid5(NAMESPACE_URL, variable_name),
                    measurement_type_version=1,
                    unit_id=None,
                    ineligibility_reason=None,
                    unit=next(iter(facts["units"]), None),
                    method=next(iter(facts["methods"]), None),
                    basis=next(iter(facts["bases"]), None),
                    missing_absolute_count=0,
                    legacy_identity_count=facts["legacy"],
                    missing_time_count=facts["missing_time"],
                    non_numeric_count=facts["non_numeric"],
                    plottable_count=facts["plottable"],
                )
                for (run_id, variable_name), facts in sorted(metadata.items())
            )
            return RetainedMeasurementResult(
                rows=tuple(retained_rows),
                series_metadata=series_metadata,
                metadata_incomplete_counts=metadata_incomplete,
            )

        monkeypatch.setattr(
            "app.services.series_queries.select_retained_measurements",
            select_for_test,
        )

    def _create_mock_run(self, **overrides):
        run = MagicMock()
        run.id = overrides.get("id", uuid4())
        run.name = overrides.get("name", "Test Run")
        run.status = overrides.get("status", "completed")
        run.data_revision = overrides.get("data_revision", 0)
        run.description = overrides.get("description", "Run description")
        run.timezone = overrides.get("timezone", "UTC")
        run.origin_ts_utc = overrides.get("origin_ts_utc")
        run.origin_kind = overrides.get("origin_kind")
        run.run_start_ts_utc = overrides.get("run_start_ts_utc", datetime.now(timezone.utc))
        run.run_end_ts_utc = overrides.get("run_end_ts_utc")
        run.run_metadata = overrides.get("run_metadata", {"source": "test"})
        for field in (
            "program",
            "site",
            "organism",
            "product",
            "model_key",
            "operation_mode",
            "anomaly_profile",
            "campaign",
            "scale_l",
            "seed",
            "tags",
        ):
            setattr(run, field, run.run_metadata.get(field))
        run.experiment_id = overrides.get("experiment_id", uuid4())
        run.created_at = overrides.get("created_at", datetime.now(timezone.utc))
        run.updated_at = overrides.get("updated_at", datetime.now(timezone.utc))
        return run

    def _create_mock_measurement(self, **overrides):
        measurement = MagicMock()
        measurement.id = overrides.get("id", uuid4())
        measurement.run_id = overrides.get("run_id", uuid4())
        measurement.time_hours = overrides.get("time_hours", 0.0)
        measurement.ts_utc = overrides.get("ts_utc")
        measurement.value_numeric = overrides.get("value_numeric", 1.0)
        measurement.quality = overrides.get("quality", "good")
        measurement.measurement_metadata = overrides.get(
            "measurement_metadata",
            {
                "variable_name": "OD600",
                "variable_display_name": "OD600",
                "unit_symbol": "AU",
            },
        )
        return measurement

    def _create_mock_measurement_type(self, **overrides):
        metric = MagicMock()
        metric.id = overrides.get("id", uuid4())
        metric.code = overrides.get("code", "OD600")
        metric.name = overrides.get("name", metric.code)
        return metric

    @staticmethod
    def _curated_count_query(rows):
        """Mock the per-run curated measurement count aggregate."""
        query = MagicMock()
        query.filter.return_value.group_by.return_value.all.return_value = rows
        return query

    @staticmethod
    def _duplicate_warning_query(step_details=()):
        """Mock the canonical-job read behind the run-data duplicate-time warning."""
        query = MagicMock()
        query.join.return_value = query
        query.filter.return_value = query
        query.distinct.return_value = query
        query.order_by.return_value = query
        query.all.return_value = [(details,) for details in step_details]
        return query

    @staticmethod
    def _unresolved_mapping_query(rows):
        """Mock the per-run unmapped metric-mapping count aggregate."""
        query = MagicMock()
        query.join.return_value.filter.return_value.group_by.return_value.all.return_value = rows
        return query

    def _measurement_rows_query(self, rows):
        query_rows = []
        for row in rows:
            if isinstance(row, tuple):
                query_rows.append(row)
                continue
            metadata = row.measurement_metadata or {}
            variable_name = metadata.get("variable_name")
            if not variable_name:
                query_rows.append(row)
                continue
            metric = MagicMock()
            metric.code = variable_name
            metric.name = metadata.get("variable_display_name") or variable_name
            query_rows.append((row, metric))

        self._retained_source_rows = [
            row if isinstance(row, tuple) else (row, None) for row in query_rows
        ]

        query = MagicMock()
        query.outerjoin.return_value = query
        query.filter.return_value = query
        query.order_by.return_value = query
        query.all.return_value = query_rows
        return query

    def _create_mock_event(self, **overrides):
        event = MagicMock()
        event.id = overrides.get("id", uuid4())
        event.event_type = overrides.get("event_type", "inoculation")
        event.event_ts_utc = overrides.get("event_ts_utc", datetime.now(timezone.utc))
        event.time_source = overrides.get("time_source", "manual")
        event.description = overrides.get("description", "Event description")
        event.created_at = overrides.get("created_at", datetime.now(timezone.utc))
        event.created_by = overrides.get("created_by", "tester")
        return event

    @staticmethod
    def _client_with_db(db):
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_scientific_db] = lambda: db
        app.dependency_overrides[require_auth] = lambda: Principal(
            id=uuid4(),
            display_name="test",
            principal_type="service",
            roles=["admin"],
        )
        return TestClient(app)

    @staticmethod
    def _clear_overrides():
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_scientific_db, None)
        app.dependency_overrides.pop(require_auth, None)

    def test_list_runs_returns_runs(self):
        from app.api.endpoints.runs import RunDiscoveryFilters, list_runs

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_run = self._create_mock_run()

        mock_query.filter.return_value = mock_query
        mock_query.count.return_value = 1
        mock_query.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [
            mock_run
        ]
        mock_db.query.return_value = mock_query

        result = list_runs(
            request=make_mock_request(),
            filters=RunDiscoveryFilters(
                statuses=(),
                experiment_id=None,
                search=None,
                program=None,
                site=None,
                organism=None,
                product=None,
                model_key=None,
                operation_mode=None,
                anomaly_profile=None,
                campaign=None,
                seed=None,
                scale_l_min=None,
                scale_l_max=None,
                tags=(),
            ),
            limit=50,
            offset=0,
            db=mock_db,
        )

        assert result.total == 1
        assert result.runs[0].id == str(mock_run.id)
        assert result.runs[0].experiment_id == str(mock_run.experiment_id)

    @staticmethod
    def _list_runs_query(rows, total=1):
        """A db mock whose run query records the ORDER BY the endpoint asked for."""
        query = MagicMock()
        query.filter.return_value = query
        query.count.return_value = total
        query.order_by.return_value.offset.return_value.limit.return_value.all.return_value = rows
        return query

    @staticmethod
    def _no_filters():
        from app.api.endpoints.runs import RunDiscoveryFilters

        return RunDiscoveryFilters(
            statuses=(),
            experiment_id=None,
            search=None,
            program=None,
            site=None,
            organism=None,
            product=None,
            model_key=None,
            operation_mode=None,
            anomaly_profile=None,
            campaign=None,
            seed=None,
            scale_l_min=None,
            scale_l_max=None,
            tags=(),
        )

    @staticmethod
    def _compiled(criteria):
        return [
            str(
                criterion.compile(
                    dialect=postgresql.dialect(),
                    compile_kwargs={"literal_binds": True},
                )
            )
            for criterion in criteria
        ]

    def test_list_runs_rejects_unassigned_with_experiment(self):
        from app.api.endpoints.runs import _run_discovery_filters
        with pytest.raises(HTTPException, match="unassigned cannot be combined"):
            _run_discovery_filters(unassigned=True, experiment_id=uuid4())

    def test_list_runs_defaults_to_newest_first(self):
        from app.api.endpoints.runs import list_runs

        mock_db = MagicMock()
        mock_query = self._list_runs_query([self._create_mock_run()])
        mock_db.query.return_value = mock_query

        list_runs(
            request=make_mock_request(),
            filters=self._no_filters(),
            limit=50,
            offset=0,
            db=mock_db,
        )

        ordering = self._compiled(mock_query.order_by.call_args.args)
        assert ordering == ["runs.created_at DESC NULLS LAST", "runs.id DESC"]

    def test_list_runs_orders_by_the_requested_field(self):
        from app.api.endpoints.runs import list_runs

        mock_db = MagicMock()
        mock_query = self._list_runs_query([self._create_mock_run()])
        mock_db.query.return_value = mock_query

        list_runs(
            request=make_mock_request(),
            filters=self._no_filters(),
            sort="name",
            order="asc",
            limit=50,
            offset=0,
            db=mock_db,
        )

        ordering = self._compiled(mock_query.order_by.call_args.args)
        assert ordering == ["runs.name ASC NULLS LAST", "runs.id DESC"]

    @pytest.mark.parametrize("field", get_args(RunSortField))
    def test_every_allowed_sort_field_orders_by_something_of_its_own(self, field):
        from app.api.endpoints.runs import _run_sort_criteria

        ascending, tiebreak = self._compiled(_run_sort_criteria(field, "asc"))
        (descending, _) = self._compiled(_run_sort_criteria(field, "desc"))

        assert ascending.endswith("ASC NULLS LAST")
        assert descending.endswith("DESC NULLS LAST")
        assert tiebreak == "runs.id DESC"

    def test_sort_fields_do_not_share_an_expression(self):
        from app.api.endpoints.runs import _run_sort_criteria

        expressions = {
            self._compiled(_run_sort_criteria(field, "asc"))[0]
            for field in get_args(RunSortField)
        }
        assert len(expressions) == len(get_args(RunSortField))

    @pytest.mark.parametrize("field", ["program", "site", "scale_l"])
    def test_metadata_sort_fields_read_the_metadata_column(self, field):
        from app.api.endpoints.runs import _run_sort_criteria

        expression = self._compiled(_run_sort_criteria(field, "asc"))[0]
        assert f"runs.metadata -> '{field}'" in expression

    def test_duration_sort_uses_the_absolute_span(self):
        from app.api.endpoints.runs import _run_sort_criteria

        expression = self._compiled(_run_sort_criteria("duration_hours", "desc"))[0]
        assert expression.startswith("runs.run_end_ts_utc - runs.run_start_ts_utc")

    @pytest.mark.parametrize(
        "query_string",
        ["sort=metadata", "sort=workspace_id", "sort=", "order=sideways", "order=DESC"],
    )
    def test_list_runs_rejects_sort_outside_the_allowlist(self, query_string):
        mock_db = MagicMock()
        try:
            with self._client_with_db(mock_db) as client:
                response = client.get(f"/api/runs?{query_string}")
        finally:
            self._clear_overrides()

        assert response.status_code == 422

    def test_get_run_not_found(self):
        from app.api.endpoints.runs import get_run

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query

        with pytest.raises(HTTPException) as exc:
            get_run(
                request=make_mock_request(),
                run_id=str(uuid4()),
                response=Response(),
                db=mock_db,
            )

        assert exc.value.status_code == 404

    def test_get_run_returns_detail(self):
        from app.api.endpoints.runs import get_run

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_run = self._create_mock_run()
        mock_query.filter.return_value.first.return_value = mock_run
        mock_db.query.return_value = mock_query

        wire_response = Response()
        result = get_run(
            request=make_mock_request(),
            run_id=str(mock_run.id),
            response=wire_response,
            db=mock_db,
        )

        assert result.id == str(mock_run.id)
        assert result.run_metadata["source"] == "test"
        assert wire_response.headers["cache-control"] == "private, no-cache"
        assert wire_response.headers["etag"].startswith('"')

        not_modified = get_run(
            request=make_mock_request(),
            run_id=str(mock_run.id),
            response=Response(),
            if_none_match=wire_response.headers["etag"],
            db=mock_db,
        )
        assert isinstance(not_modified, Response)
        assert not_modified.status_code == 304
        assert not_modified.headers["etag"] == wire_response.headers["etag"]

    def test_get_run_data_aggregates_variables(self):
        from app.api.endpoints.runs import get_run_data

        mock_db = MagicMock()
        mock_run = self._create_mock_run()

        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = mock_run

        od_metric = self._create_mock_measurement_type(code="OD600", name="OD 600")
        temperature_metric = self._create_mock_measurement_type(
            code="temperature",
            name="Temperature",
        )
        measurements = [
            (
                self._create_mock_measurement(
                    time_hours=0.0,
                    value_numeric=0.8,
                    measurement_metadata={
                        "variable_name": "legacy_od",
                        "variable_display_name": "OD600",
                        "unit_symbol": "AU",
                    },
                ),
                od_metric,
            ),
            (
                self._create_mock_measurement(
                    time_hours=1.0,
                    value_numeric=1.2,
                    measurement_metadata={
                        "variable_name": "legacy_od",
                        "variable_display_name": "OD600",
                        "unit_symbol": "AU",
                    },
                ),
                od_metric,
            ),
            (
                self._create_mock_measurement(
                    time_hours=0.0,
                    value_numeric=37.0,
                    measurement_metadata={
                        "variable_name": "legacy_temperature",
                        "variable_display_name": "Temperature",
                        "unit_symbol": "C",
                    },
                ),
                temperature_metric,
            ),
        ]

        measurement_query = self._measurement_rows_query(measurements)

        mock_db.query.side_effect = [
            run_query,
            measurement_query,
            self._duplicate_warning_query(),
        ]

        wire_response = Response()
        result = get_run_data(
            series_representation="acquisition-v1",
            request=make_mock_request(),
            run_id=str(mock_run.id),
            response=wire_response,
            max_points=1000,
            quality=None,
            rev="0",
            catalog="a" * 64,
            actor="test",
            db=mock_db,
        )

        assert result.run_id == str(mock_run.id)
        assert result.unified_time == [0.0, 1.0]
        variables = {v.variable_name: v for v in result.variables}
        assert set(variables.keys()) == {"OD600", "temperature"}
        assert variables["OD600"].values == [0.8, 1.2]
        assert variables["temperature"].times == [0.0]
        assert variables["temperature"].values == [37.0]
        assert variables["temperature"].original_point_count == 1
        assert result.downsampled is False
        assert result.downsample_method is None
        assert wire_response.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert wire_response.headers["vary"] == "Authorization, Cookie, X-Workspace-ID"

    def test_get_run_data_downsamples_variables_with_unified_time(self):
        from app.api.endpoints.runs import get_run_data

        mock_db = MagicMock()
        mock_run = self._create_mock_run()

        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = mock_run

        measurements = [
            self._create_mock_measurement(
                time_hours=float(t),
                value_numeric=float(t * 10),
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            )
            for t in range(20)
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [
            run_query,
            measurement_query,
            self._duplicate_warning_query(),
        ]

        wire_response = Response()
        result = get_run_data(
            series_representation="acquisition-v1",
            request=make_mock_request(),
            run_id=str(mock_run.id),
            response=wire_response,
            max_points=10,
            quality=None,
            actor="test",
            db=mock_db,
        )

        assert len(result.unified_time) == 10
        od_var = next(v for v in result.variables if v.variable_name == "OD600")
        assert len(od_var.times) == len(result.unified_time)
        assert len(od_var.values) == len(od_var.times)
        assert set(od_var.times) == set(result.unified_time)

    def test_get_run_data_keeps_sparse_variable_beside_dense_variable(self):
        from app.api.endpoints.runs import get_run_data

        mock_db = MagicMock()
        mock_run = self._create_mock_run()

        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = mock_run

        def measurement_row(variable: str, time_hours: float, value: float):
            metric = SimpleNamespace(code=variable, name=variable)
            measurement = SimpleNamespace(
                run_id=mock_run.id,
                time_hours=time_hours,
                ts_utc=None,
                value_numeric=value,
                quality="good",
                measurement_metadata={"unit_symbol": "AU"},
            )
            return (measurement, metric)

        dense_rows = [
            measurement_row("DO", index / 3600.0, float(index % 97)) for index in range(500)
        ]
        sparse_rows = [
            measurement_row("offline_glucose", float(index), 10.0 + index) for index in range(25)
        ]

        measurement_query = self._measurement_rows_query(dense_rows + sparse_rows)
        mock_db.query.side_effect = [
            run_query,
            measurement_query,
            self._duplicate_warning_query(),
        ]

        wire_response = Response()
        result = get_run_data(
            series_representation="acquisition-v1",
            request=make_mock_request(),
            run_id=str(mock_run.id),
            response=wire_response,
            max_points=100,
            quality=None,
            actor="test",
            db=mock_db,
        )

        variables = {variable.variable_name: variable for variable in result.variables}
        sparse = variables["offline_glucose"]
        assert len(sparse.times) == 25
        assert sparse.times == [float(index) for index in range(25)]
        assert sparse.original_point_count == 25
        assert sparse.downsampled is False

        dense = variables["DO"]
        assert len(dense.times) <= 100
        assert min(dense.values) == 0.0
        assert max(dense.values) == 96.0
        assert dense.original_point_count == 500
        assert dense.downsampled is True

        assert result.downsampled is True
        assert result.downsample_method == "minmax"

        # unified_time is the union of the kept per-variable grids, so it may
        # exceed max_points.
        assert set(result.unified_time) == set(dense.times) | set(sparse.times)

    def test_get_run_data_filters_by_quality(self):
        from app.api.endpoints.runs import get_run_data

        mock_db = MagicMock()
        mock_run = self._create_mock_run()

        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = mock_run

        filtered_measurements = [
            self._create_mock_measurement(
                time_hours=0.0,
                value_numeric=0.8,
                quality="good",
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            ),
        ]

        measurement_query = self._measurement_rows_query(filtered_measurements)
        mock_db.query.side_effect = [
            run_query,
            measurement_query,
            self._duplicate_warning_query(),
        ]

        wire_response = Response()
        result = get_run_data(
            series_representation="acquisition-v1",
            request=make_mock_request(),
            run_id=str(mock_run.id),
            response=wire_response,
            max_points=1000,
            quality="good",
            actor="test",
            db=mock_db,
        )

        assert result.unified_time == [0.0]
        assert result.variables[0].values == [0.8]
        assert wire_response.headers["cache-control"] == "private, no-store"
        assert wire_response.headers["vary"] == "Authorization, Cookie, X-Workspace-ID"

    def test_get_run_data_rejects_a_stale_revision_before_measurement_selection(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from app.api.endpoints.runs import get_run_data

        mock_db = MagicMock()
        mock_run = self._create_mock_run(data_revision=8)
        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = mock_run
        mock_db.query.return_value = run_query
        selector = MagicMock()
        monkeypatch.setattr("app.services.series_queries.select_retained_measurements", selector)

        with pytest.raises(HTTPException) as exc:
            get_run_data(
                series_representation="acquisition-v1",
                request=make_mock_request(),
                run_id=str(mock_run.id),
                response=Response(),
                max_points=1000,
                quality=None,
                rev="7",
                actor="test",
                db=mock_db,
            )

        assert exc.value.status_code == 409
        assert exc.value.detail == {
            "code": "run_data_revision_mismatch",
            "current_data_revision": "8",
            "current_catalog_fingerprint": "a" * 64,
        }
        assert exc.value.headers == {
            "Cache-Control": "private, no-store",
            "Vary": "Authorization, Cookie, X-Workspace-ID",
        }
        selector.assert_not_called()

    @pytest.mark.parametrize(
        "value",
        ["", "+1", "-1", "01", "1.0", "1e2", "9223372036854775808"],
    )
    def test_revision_wire_parser_rejects_noncanonical_or_out_of_range_values(self, value):
        with pytest.raises(ValueError):
            parse_data_revision_wire(value)

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("0", 0), ("7", 7), ("9223372036854775807", 9223372036854775807)],
    )
    def test_revision_wire_parser_accepts_canonical_values(self, value, expected):
        assert parse_data_revision_wire(value) == expected

    @pytest.mark.parametrize("endpoint", ["detail", "comparison"])
    def test_shared_selector_failure_never_runs_a_legacy_measurement_read(
        self,
        endpoint: str,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from app.api.endpoints.runs import compare_runs, get_run_data

        def fail_selector(*_args, **_kwargs):
            raise RuntimeError("retained selector failed")

        monkeypatch.setattr(
            "app.services.series_queries.select_retained_measurements",
            fail_selector,
        )
        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID)
        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = run
        run_query.filter.return_value.all.return_value = [run]
        mock_db.query.return_value = run_query

        with pytest.raises(RuntimeError, match="retained selector failed"):
            if endpoint == "detail":
                get_run_data(
                    series_representation="acquisition-v1",
                    request=make_mock_request(),
                    run_id=RUN_A_ID,
                    response=Response(),
                    max_points=10,
                    quality=None,
                    actor="test",
                    db=mock_db,
                )
            else:
                compare_runs(
                    request=make_mock_request(),
                    comparison=RunComparisonRequest(
                        series_representation="acquisition-v1", run_ids=[RUN_A_ID]
                    ),
                    actor="test",
                    db=mock_db,
                )

        assert all(Measurement not in call.args for call in mock_db.query.call_args_list)

    @pytest.mark.parametrize("component", [None, "acquisition-v0"])
    def test_scientific_reads_reject_unaddressed_series_representation(self, component):
        mock_db = MagicMock()
        params = {} if component is None else {"series_representation": component}
        payload = {"run_ids": [RUN_A_ID], **params}
        try:
            with self._client_with_db(mock_db) as client:
                detail = client.get(f"/api/runs/{RUN_A_ID}/data", params=params)
                comparison = client.post("/api/runs/compare", json=payload)
        finally:
            self._clear_overrides()

        assert detail.status_code == comparison.status_code == 422
        assert any(error["loc"][-1] == "series_representation" for error in detail.json()["detail"])
        assert any(
            error["loc"][-1] == "series_representation" for error in comparison.json()["detail"]
        )
        mock_db.query.assert_not_called()

    def test_get_run_data_rejects_max_points_below_boundary(self):
        mock_db = MagicMock()
        try:
            with self._client_with_db(mock_db) as client:
                response = client.get(
                    "/api/runs/run-1/data?series_representation=acquisition-v1&max_points=9"
                )
        finally:
            self._clear_overrides()

        assert response.status_code == 422

    def test_get_run_data_rejects_max_points_above_boundary(self):
        mock_db = MagicMock()
        try:
            with self._client_with_db(mock_db) as client:
                response = client.get(
                    "/api/runs/run-1/data?series_representation=acquisition-v1&max_points=10001"
                )
        finally:
            self._clear_overrides()

        assert response.status_code == 422

    def test_get_run_data_rejects_invalid_quality_filter(self):
        run_id = uuid4()
        mock_db = MagicMock()
        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = self._create_mock_run(id=run_id)
        mock_db.query.return_value = run_query

        try:
            with self._client_with_db(mock_db) as client:
                response = client.get(
                    f"/api/runs/{run_id}/data?series_representation=acquisition-v1&quality=questionable"
                )
        finally:
            self._clear_overrides()

        assert response.status_code == 422
        assert response.json()["detail"] == (
            "quality must be one of: good, suspect, bad (got 'questionable')"
        )

    def test_compare_runs_returns_sparse_real_measurements(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run_a = self._create_mock_run(id=RUN_A_ID, name="Run A", data_revision=7)
        run_b = self._create_mock_run(id=RUN_B_ID, name="Run B", data_revision=11)

        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run_b, run_a]

        od_metric = self._create_mock_measurement_type(code="OD600", name="OD 600")
        ph_metric = self._create_mock_measurement_type(code="pH", name="pH")
        measurements = [
            (
                self._create_mock_measurement(
                    run_id=RUN_A_ID,
                    time_hours=0.0,
                    value_numeric=0.5,
                    measurement_metadata={
                        "variable_name": "legacy_od",
                        "variable_display_name": "OD600",
                        "unit_symbol": "AU",
                    },
                ),
                od_metric,
            ),
            (
                self._create_mock_measurement(
                    run_id=RUN_A_ID,
                    time_hours=2.0,
                    value_numeric=1.1,
                    measurement_metadata={
                        "variable_name": "legacy_od",
                        "variable_display_name": "OD600",
                        "unit_symbol": "AU",
                    },
                ),
                od_metric,
            ),
            (
                self._create_mock_measurement(
                    run_id=RUN_B_ID,
                    time_hours=1.0,
                    value_numeric=0.8,
                    measurement_metadata={
                        "variable_name": "legacy_od",
                        "variable_display_name": "OD600",
                        "unit_symbol": "AU",
                    },
                ),
                od_metric,
            ),
            (
                self._create_mock_measurement(
                    run_id=RUN_A_ID,
                    time_hours=0.0,
                    value_numeric=7.0,
                    measurement_metadata={
                        "variable_name": "legacy_ph",
                        "variable_display_name": "pH",
                        "unit_symbol": "pH",
                    },
                ),
                ph_metric,
            ),
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID, RUN_B_ID],
                metrics=["OD600", "pH"],
            ),
            actor="test",
            db=mock_db,
        )

        assert [run.id for run in result.runs] == [RUN_A_ID, RUN_B_ID]
        assert result.model_dump(mode="json")["input_revisions"] == [
            {"run_id": RUN_A_ID, "data_revision": "7"},
            {"run_id": RUN_B_ID, "data_revision": "11"},
        ]
        assert [run.data_revision for run in result.runs] == [7, 11]
        assert result.alignment.mode == "relative"
        assert result.alignment.x_field == "time_hours"
        assert result.alignment.interpolation == "none"
        assert [(item.run_id, item.variable_name) for item in result.series] == [
            (RUN_A_ID, "OD600"),
            (RUN_A_ID, "pH"),
            (RUN_B_ID, "OD600"),
        ]

        run_a_od = result.series[0]
        assert run_a_od.frame == "run_relative"
        assert [point.time_hours for point in run_a_od.points] == [0.0, 2.0]
        assert [point.value for point in run_a_od.points] == [0.5, 1.1]
        assert [item.model_dump(exclude={"descriptor"}) for item in result.missing_series] == [
            {
                "run_id": RUN_B_ID,
                "variable_name": "pH",
                "reason": "no_numeric_measurements",
            }
        ]

    def test_compare_runs_warns_when_absolute_timestamps_are_missing(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")

        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]

        measurements = [
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=0.0,
                ts_utc=None,
                value_numeric=0.5,
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            )
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID],
                metrics=["OD600"],
                alignment="absolute",
            ),
            actor="test",
            db=mock_db,
        )

        assert result.alignment.x_field == "ts_utc"
        assert result.series == []
        assert result.missing_series[0].reason == "missing_absolute_timestamps"
        assert result.missing_series[0].descriptor.view.frame == "absolute"
        assert [
            (warning.code, warning.detail.get("run_id"), warning.detail.get("variable_name"))
            for warning in result.warnings
        ] == [("missing_absolute_timestamps", RUN_A_ID, "OD600")]

    def test_compare_runs_downsamples_each_series_and_warns(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]

        measurements = [
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=float(index),
                value_numeric=float(index),
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            )
            for index in range(25)
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID],
                metrics=["OD600"],
                max_points_per_series=10,
            ),
            actor="test",
            db=mock_db,
        )

        assert result.series[0].point_count == 10
        assert result.series[0].original_point_count == 25
        assert result.series[0].downsampled is True
        assert [point.time_hours for point in result.series[0].points] == [
            0.0,
            1.0,
            5.0,
            6.0,
            11.0,
            12.0,
            17.0,
            18.0,
            23.0,
            24.0,
        ]
        assert [
            (warning.code, warning.detail.get("variable_name")) for warning in result.warnings
        ] == [
            ("series_downsampled", "OD600")
        ]

    def test_compare_runs_absolute_warning_uses_full_series(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]
        now = datetime.now(timezone.utc)

        measurements = [
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=float(index),
                ts_utc=now if index != 3 else None,
                value_numeric=float(index),
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            )
            for index in range(25)
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID],
                metrics=["OD600"],
                alignment="absolute",
                max_points_per_series=10,
            ),
            actor="test",
            db=mock_db,
        )

        assert "missing_absolute_timestamps" in {warning.code for warning in result.warnings}

    def test_compare_runs_warns_for_unit_mismatch_and_skipped_rows(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run_a = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_b = self._create_mock_run(id=RUN_B_ID, name="Run B")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run_a, run_b]

        measurements = [
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=0.0,
                value_numeric=0.5,
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            ),
            self._create_mock_measurement(
                run_id=RUN_B_ID,
                time_hours=0.0,
                value_numeric=0.8,
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "g/L",
                },
            ),
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=1.0,
                value_numeric=None,
                measurement_metadata={
                    "variable_name": "OD600",
                    "variable_display_name": "OD600",
                    "unit_symbol": "AU",
                },
            ),
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=1.0,
                value_numeric=1.0,
                measurement_metadata={"unit_symbol": "AU"},
            ),
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1", run_ids=[RUN_A_ID, RUN_B_ID]
            ),
            actor="test",
            db=mock_db,
        )

        assert [warning.code for warning in result.warnings] == [
            "metadata_incomplete",
            "non_numeric_skipped",
            "unit_mismatch",
        ]

    def test_compare_runs_warns_for_method_basis_and_requested_unit(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run_a = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_b = self._create_mock_run(id=RUN_B_ID, name="Run B")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run_a, run_b]

        metric_a = self._create_mock_measurement_type(code="OD600", name="OD600")
        metric_a.method = "spectrophotometer"
        metric_a.basis = "wet"
        metric_b = self._create_mock_measurement_type(code="OD600", name="OD600")
        metric_b.method = "plate_reader"
        metric_b.basis = "dry"
        measurements = [
            (
                self._create_mock_measurement(
                    run_id=RUN_A_ID,
                    time_hours=0.0,
                    value_numeric=0.5,
                    measurement_metadata={"unit_symbol": "AU"},
                ),
                metric_a,
            ),
            (
                self._create_mock_measurement(
                    run_id=RUN_B_ID,
                    time_hours=0.0,
                    value_numeric=0.8,
                    measurement_metadata={"unit_symbol": "AU"},
                ),
                metric_b,
            ),
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID, RUN_B_ID],
                requested_unit="g/L",
            ),
            actor="test",
            db=mock_db,
        )

        assert [warning.code for warning in result.warnings] == [
            "unsafe_conversion",
            "method_mismatch",
            "basis_mismatch",
        ]

    def test_compare_runs_warns_for_requested_unit_without_observed_units(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]
        metric = self._create_mock_measurement_type(code="OD600", name="OD600")
        metric.method = None
        metric.basis = None
        measurements = [
            (
                self._create_mock_measurement(
                    run_id=RUN_A_ID,
                    time_hours=0.0,
                    value_numeric=0.5,
                    measurement_metadata={},
                ),
                metric,
            )
        ]

        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID],
                requested_unit="g/L",
            ),
            actor="test",
            db=mock_db,
        )

        assert [warning.code for warning in result.warnings] == ["unsafe_conversion"]
        assert result.warnings[0].detail["units"] == []

    def test_compare_runs_returns_missing_series_for_empty_measurements(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]

        measurement_query = self._measurement_rows_query([])
        mock_db.query.side_effect = [
            run_query,
            measurement_query,
            self._curated_count_query([(RUN_A_ID, 4)]),
        ]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1", run_ids=[RUN_A_ID], metrics=["OD600"]
            ),
            actor="test",
            db=mock_db,
        )

        assert result.metrics == []
        assert result.series == []
        assert result.warnings == []
        assert [item.model_dump(exclude={"descriptor"}) for item in result.missing_series] == [
            {
                "run_id": RUN_A_ID,
                "variable_name": "OD600",
                "reason": "no_numeric_measurements",
            }
        ]

    def test_compare_runs_warns_when_a_run_has_no_curated_measurements(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]

        mock_db.query.side_effect = [
            run_query,
            self._measurement_rows_query([]),
            self._curated_count_query([]),
            self._unresolved_mapping_query([(RUN_A_ID, 17)]),
        ]

        tracker = performance.PerformanceTracker()
        token = performance._tracker.set(tracker)
        try:
            result = compare_runs(
                request=make_mock_request(),
                comparison=RunComparisonRequest(
                    series_representation="acquisition-v1", run_ids=[RUN_A_ID]
                ),
                actor="test",
                db=mock_db,
            )
        finally:
            performance._tracker.reset(token)

        assert result.series == []
        assert len(result.warnings) == 1
        assert tracker.as_dict()["response_model_validation"]["warning_count"] == 1
        assert [warning.code for warning in result.warnings] == ["no_curated_measurements"]
        warning = result.warnings[0]
        assert warning.detail["run_id"] == RUN_A_ID
        assert warning.detail["unresolved_mapping_count"] == 17
        assert "no curated measurements" in warning.message

    def test_compare_runs_warns_for_legacy_metric_identity_fallback(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]
        measurement = self._create_mock_measurement(
            run_id=RUN_A_ID,
            time_hours=0.0,
            value_numeric=0.5,
            measurement_metadata={
                "variable_name": "legacy_od600",
                "variable_display_name": "Legacy OD600",
                "unit_symbol": "AU",
            },
        )

        measurement_query = self._measurement_rows_query([(measurement, None)])
        mock_db.query.side_effect = [run_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1", run_ids=[RUN_A_ID]
            ),
            actor="test",
            db=mock_db,
        )

        assert result.series[0].variable_name == "legacy_od600"
        assert [
            (warning.code, warning.detail.get("variable_name")) for warning in result.warnings
        ] == [
            ("legacy_metric_identity", "legacy_od600")
        ]

    def test_compare_runs_event_anchor_shifts_relative_time(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]
        anchor_ts = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
        event = self._create_mock_event(
            run_id=RUN_A_ID,
            event_type="inoculation",
            event_ts_utc=anchor_ts,
        )
        event.run_id = RUN_A_ID
        event_query = MagicMock()
        event_query.filter.return_value.order_by.return_value.all.return_value = [event]
        measurement = self._create_mock_measurement(
            run_id=RUN_A_ID,
            time_hours=99.0,
            ts_utc=datetime(2026, 1, 1, 14, tzinfo=timezone.utc),
            value_numeric=0.5,
            measurement_metadata={
                "variable_name": "OD600",
                "variable_display_name": "OD600",
                "unit_symbol": "AU",
            },
        )
        measurement_query = self._measurement_rows_query([measurement])
        mock_db.query.side_effect = [run_query, event_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID],
                metrics=["OD600"],
                event_anchor="inoculation",
            ),
            actor="test",
            db=mock_db,
        )

        assert result.series[0].points[0].time_hours == 2.0
        assert result.warnings == []

    def _partial_timestamp_anchor_result(
        self,
        run,
        compatibility_mode="warn",
        alignment="relative",
        second_ts_utc=None,
    ):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]
        event = self._create_mock_event(
            run_id=RUN_A_ID,
            event_type="inoculation",
            event_ts_utc=datetime(2026, 1, 1, 13, tzinfo=timezone.utc),
        )
        event.run_id = RUN_A_ID
        event_query = MagicMock()
        event_query.filter.return_value.order_by.return_value.all.return_value = [event]
        measurements = [
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=2.0,
                ts_utc=datetime(2026, 1, 1, 14, tzinfo=timezone.utc),
                value_numeric=0.8,
            ),
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=3.0,
                ts_utc=second_ts_utc,
                value_numeric=0.5,
            ),
        ]
        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, event_query, measurement_query]

        return compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID],
                metrics=["OD600"],
                alignment=alignment,
                event_anchor="inoculation",
                compatibility_mode=compatibility_mode,
            ),
            actor="test",
            db=mock_db,
        )

    def test_compare_runs_excludes_a_series_holding_a_null_timestamp(self):
        result = self._partial_timestamp_anchor_result(
            self._create_mock_run(id=RUN_A_ID, name="Run A")
        )

        assert result.series == []
        assert [item.model_dump(exclude={"descriptor"}) for item in result.missing_series] == [
            {
                "run_id": RUN_A_ID,
                "variable_name": "OD600",
                "reason": "missing_absolute_timestamps",
            }
        ]
        assert [
            (warning.code, warning.detail["missing_point_count"]) for warning in result.warnings
        ] == [("missing_absolute_timestamps", 1)]

    def test_compare_runs_excludes_partial_timestamps_under_a_derived_origin(self):
        result = self._partial_timestamp_anchor_result(
            self._create_mock_run(
                id=RUN_A_ID,
                name="Run A",
                origin_ts_utc=datetime(2026, 1, 1, 11, tzinfo=timezone.utc),
                origin_kind="derived",
            )
        )

        assert result.series == []
        assert [item.reason for item in result.missing_series] == ["missing_absolute_timestamps"]

    def test_compare_runs_excludes_a_null_timestamp_under_a_declared_origin(self):
        result = self._partial_timestamp_anchor_result(
            self._create_mock_run(
                id=RUN_A_ID,
                name="Run A",
                origin_ts_utc=datetime(2026, 1, 1, 12, tzinfo=timezone.utc),
                origin_kind="declared",
            )
        )

        assert result.series == []
        assert [item.reason for item in result.missing_series] == ["missing_absolute_timestamps"]

    def test_compare_runs_anchors_rows_the_pipeline_projected(self):
        result = self._partial_timestamp_anchor_result(
            self._create_mock_run(
                id=RUN_A_ID,
                name="Run A",
                origin_ts_utc=datetime(2026, 1, 1, 12, tzinfo=timezone.utc),
                origin_kind="declared",
            ),
            second_ts_utc=datetime(2026, 1, 1, 15, tzinfo=timezone.utc),
        )

        # Both rows carry a persisted ts_utc, the second one written by the projection the
        # declared origin ran at ingestion; the anchor is 13:00.
        assert [point.time_hours for point in result.series[0].points] == [1.0, 2.0]
        assert result.series[0].frame == "anchor_relative"
        assert result.series[0].anchor_event_type == "inoculation"
        assert result.missing_series == []
        assert result.warnings == []

    def test_compare_runs_leaves_an_absolute_request_unanchored(self):
        result = self._partial_timestamp_anchor_result(
            self._create_mock_run(id=RUN_A_ID, name="Run A"),
            alignment="absolute",
        )

        assert result.alignment.x_field == "ts_utc"
        assert result.series == []
        assert result.missing_series[0].reason == "missing_absolute_timestamps"
        assert result.missing_series[0].descriptor.view.frame == "absolute"
        assert [warning.code for warning in result.warnings] == ["missing_absolute_timestamps"]

    def test_compare_runs_strict_mode_fails_for_an_absolute_series_without_timestamps(self):
        with pytest.raises(HTTPException) as exc:
            self._partial_timestamp_anchor_result(
                self._create_mock_run(id=RUN_A_ID, name="Run A"),
                compatibility_mode="strict",
                alignment="absolute",
            )

        assert exc.value.status_code == 422
        assert exc.value.detail["warnings"][0]["code"] == "missing_absolute_timestamps"

    def test_compare_runs_excludes_a_run_without_the_anchor(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run_a = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_b = self._create_mock_run(id=RUN_B_ID, name="Run B")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run_a, run_b]
        event = self._create_mock_event(
            run_id=RUN_A_ID,
            event_type="inoculation",
            event_ts_utc=datetime(2026, 1, 1, 12, tzinfo=timezone.utc),
        )
        event.run_id = RUN_A_ID
        event_query = MagicMock()
        event_query.filter.return_value.order_by.return_value.all.return_value = [event]
        measurements = [
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=2.0,
                ts_utc=datetime(2026, 1, 1, 14, tzinfo=timezone.utc),
                value_numeric=0.8,
            ),
            self._create_mock_measurement(
                run_id=RUN_B_ID,
                time_hours=1.0,
                ts_utc=datetime(2026, 1, 1, 9, tzinfo=timezone.utc),
                value_numeric=0.5,
            ),
        ]
        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, event_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID, RUN_B_ID],
                metrics=["OD600"],
                event_anchor="inoculation",
            ),
            actor="test",
            db=mock_db,
        )

        assert [(item.run_id, item.frame) for item in result.series] == [
            (RUN_A_ID, "anchor_relative")
        ]
        assert [item.model_dump(exclude={"descriptor"}) for item in result.missing_series] == [
            {
                "run_id": RUN_B_ID,
                "variable_name": "OD600",
                "reason": "missing_anchor",
            }
        ]
        assert [warning.code for warning in result.warnings] == ["missing_anchor"]

    def test_compare_runs_strict_mode_fails_for_missing_absolute_timestamps(self):
        with pytest.raises(HTTPException) as exc:
            self._partial_timestamp_anchor_result(
                self._create_mock_run(id=RUN_A_ID, name="Run A"),
                compatibility_mode="strict",
            )

        assert exc.value.status_code == 422
        assert exc.value.detail["warnings"][0]["code"] == "missing_absolute_timestamps"

    def test_compare_runs_strict_mode_fails_for_missing_phase(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]
        phase_query = MagicMock()
        phase_query.filter.return_value.all.return_value = []
        measurement_query = self._measurement_rows_query([])
        mock_db.query.side_effect = [run_query, phase_query, measurement_query]

        with pytest.raises(HTTPException) as exc:
            compare_runs(
                request=make_mock_request(),
                comparison=RunComparisonRequest(
                    series_representation="acquisition-v1",
                    run_ids=[RUN_A_ID],
                    metrics=["OD600"],
                    phase_filter="production",
                    compatibility_mode="strict",
                ),
                actor="test",
                db=mock_db,
            )

        assert exc.value.status_code == 422
        assert exc.value.detail["warnings"][0]["code"] == "missing_phase"

    def test_compare_runs_filters_measurements_to_phase_interval(self):
        from app.api.endpoints.runs import compare_runs

        mock_db = MagicMock()
        run = self._create_mock_run(id=RUN_A_ID, name="Run A")
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [run]
        phase = MagicMock()
        phase.run_id = RUN_A_ID
        phase.phase_type = "production"
        phase.start_time_hours = 1.0
        phase.end_time_hours = 2.0
        phase.start_ts_utc = None
        phase.end_ts_utc = None
        phase_query = MagicMock()
        phase_query.filter.return_value.all.return_value = [phase]
        measurements = [
            self._create_mock_measurement(
                run_id=RUN_A_ID,
                time_hours=1.5,
                value_numeric=0.8,
            ),
        ]
        measurement_query = self._measurement_rows_query(measurements)
        mock_db.query.side_effect = [run_query, phase_query, measurement_query]

        result = compare_runs(
            request=make_mock_request(),
            comparison=RunComparisonRequest(
                series_representation="acquisition-v1",
                run_ids=[RUN_A_ID],
                metrics=["OD600"],
                phase_filter="production",
            ),
            actor="test",
            db=mock_db,
        )

        assert [point.time_hours for point in result.series[0].points] == [1.5]
        assert result.warnings == []

    def test_compare_runs_preserves_legacy_missing_run_detail(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ):
        from app.api.endpoints.runs import compare_runs

        monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "false")
        mock_db = MagicMock()
        run_query = MagicMock()
        run_query.filter.return_value.all.return_value = [self._create_mock_run(id=RUN_A_ID)]
        mock_db.query.return_value = run_query

        with pytest.raises(HTTPException) as exc:
            compare_runs(
                request=make_mock_request(),
                comparison=RunComparisonRequest(
                    series_representation="acquisition-v1", run_ids=[RUN_A_ID, RUN_MISSING_ID]
                ),
                actor="test",
                db=mock_db,
            )

        assert exc.value.status_code == 404
        assert exc.value.detail == {
            "message": "Run not found",
            "run_ids": [RUN_MISSING_ID],
        }

    def test_compare_runs_route_rejects_low_max_points(self):
        mock_db = MagicMock()
        try:
            with self._client_with_db(mock_db) as client:
                response = client.post(
                    "/api/runs/compare",
                    json={
                        "series_representation": "acquisition-v1",
                        "run_ids": [RUN_A_ID],
                        "max_points_per_series": 9,
                    },
                )
        finally:
            self._clear_overrides()

        assert response.status_code == 422

    def test_get_run_events_returns_events(self):
        from app.api.endpoints.runs import get_run_events

        mock_db = MagicMock()
        mock_run = self._create_mock_run()

        run_query = MagicMock()
        run_query.filter.return_value.first.return_value = mock_run

        events = [
            self._create_mock_event(event_type="inoculation"),
            self._create_mock_event(event_type="feed_start"),
        ]

        event_query = MagicMock()
        event_query.filter.return_value.order_by.return_value.all.return_value = events

        mock_db.query.side_effect = [run_query, event_query]

        result = get_run_events(
            request=make_mock_request(), run_id=str(mock_run.id), db=mock_db
        )

        assert result.run_id == str(mock_run.id)
        assert result.total == 2
        assert [e.event_type for e in result.events] == ["inoculation", "feed_start"]

    def test_event_and_phase_mutations_return_exact_revisions(self, monkeypatch):
        from app.api.endpoints import runs as runs_endpoint

        run = SimpleNamespace(id=uuid4(), workspace_id=uuid4(), data_revision=4)
        now = datetime.now(timezone.utc)

        class MutationDB:
            def __init__(self):
                self.added = []
                self.commits = 0

            def add(self, value):
                self.added.append(value)

            def flush(self):
                for value in self.added:
                    if value.id is None:
                        value.id = uuid4()
                    if value.created_at is None:
                        value.created_at = now
                    if getattr(value, "updated_at", None) is None:
                        value.updated_at = now

            def commit(self):
                self.commits += 1

        db = MutationDB()
        bump_calls = []

        def fake_bump(db, *, workspace_id, run_ids):
            ids = list(run_ids)
            bump_calls.append((workspace_id, ids))
            run.data_revision += 1
            return (
                RunDataRevision(
                    run_id=ids[0],
                    data_revision=run.data_revision,
                ),
            )

        monkeypatch.setattr(runs_endpoint, "_get_scoped_run_or_404", lambda *args: run)
        monkeypatch.setattr(runs_endpoint, "_validate_phase_event", lambda *args: None)
        monkeypatch.setattr(runs_endpoint, "log_event", lambda *args, **kwargs: True)
        monkeypatch.setattr(runs_endpoint, "bump_run_data_revisions", fake_bump)

        event = inspect.unwrap(runs_endpoint.create_run_event)(
            request=make_mock_request(),
            run_id=str(run.id),
            event=RunEventCreate(event_type="feed_start"),
            actor=Principal(
                id=uuid4(),
                display_name="tester",
                principal_type="service",
                roles=["admin"],
            ),
            db=db,
        )
        phase = inspect.unwrap(runs_endpoint.create_run_phase)(
            request=make_mock_request(),
            run_id=run.id,
            phase=ProcessPhaseCreate(
                phase_type="feed",
                start_time_hours=0,
                end_time_hours=1,
                description="same",
            ),
            actor=Principal(
                id=uuid4(),
                display_name="tester",
                principal_type="service",
                roles=["admin"],
            ),
            db=db,
        )

        stored_phase = db.added[-1]
        monkeypatch.setattr(
            runs_endpoint,
            "_get_process_phase_or_404",
            lambda *args: stored_phase,
        )
        identical = inspect.unwrap(runs_endpoint.update_run_phase)(
            request=make_mock_request(),
            run_id=run.id,
            phase_id=stored_phase.id,
            phase_update=ProcessPhaseUpdate(description="same"),
            actor=Principal(
                id=uuid4(),
                display_name="tester",
                principal_type="service",
                roles=["admin"],
            ),
            db=db,
        )
        changed = inspect.unwrap(runs_endpoint.update_run_phase)(
            request=make_mock_request(),
            run_id=run.id,
            phase_id=stored_phase.id,
            phase_update=ProcessPhaseUpdate(description="changed"),
            actor=Principal(
                id=uuid4(),
                display_name="tester",
                principal_type="service",
                roles=["admin"],
            ),
            db=db,
        )

        assert event.model_dump(mode="json")["data_revision"] == "5"
        assert phase.model_dump(mode="json")["data_revision"] == "6"
        assert identical.model_dump(mode="json")["data_revision"] == "6"
        assert changed.model_dump(mode="json")["data_revision"] == "7"
        assert bump_calls == [
            (run.workspace_id, [run.id]),
            (run.workspace_id, [run.id]),
            (run.workspace_id, [run.id]),
        ]


RUN_MUTATION_PATH = "/api/runs/{run_id}"


class FakeRunMutationQuery:
    """Chainable query double that records criteria and returns the given run without predicates."""

    def __init__(self, run):
        self.run = run
        self.filter_calls = 0
        self.criteria = []
        self.locked = False

    def filter(self, *args, **kwargs):
        self.filter_calls += 1
        self.criteria.extend(args)
        return self

    def with_for_update(self, *args, **kwargs):
        self.locked = True
        return self

    def first(self):
        return self.run


class FakeRunMutationDB:
    """DB double recording staged audit rows, flushes, commits, and refreshes."""

    def __init__(self, run=None):
        self.run = run
        self.query_object = None
        self.audit_rows = []
        self.flushes = 0
        self.committed = False
        self.refreshed = []

    def query(self, model):
        assert model is Run
        self.query_object = FakeRunMutationQuery(self.run)
        return self.query_object

    def execute(self, statement):
        if statement.is_select:
            result = MagicMock()
            result.mappings.return_value.all.return_value = []
            return result
        self.audit_rows.append(statement.compile(dialect=postgresql.dialect()).params)

    def flush(self):
        self.flushes += 1

    def commit(self):
        self.committed = True

    def refresh(self, instance):
        self.refreshed.append(instance)


def _compiled_predicates(criteria):
    """Render captured query criteria as literal SQL so predicates are assertable."""
    return [
        str(
            criterion.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        for criterion in criteria
    ]


def _stored_run(**overrides):
    """Build a persisted-run stand-in carrying every RunDetail field."""
    now = datetime.now(timezone.utc)
    values = {
        "id": uuid4(),
        "workspace_id": uuid4(),
        "experiment_id": None,
        "name": "Fed-batch 12",
        "description": "Original description",
        "status": "completed",
        "data_revision": 0,
        "timezone": "UTC",
        "origin_ts_utc": None,
        "origin_kind": None,
        "run_start_ts_utc": now,
        "run_end_ts_utc": None,
        "run_metadata": {"program": "alpha"},
        "created_at": now,
        "updated_at": now,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _workspace_actor(workspace_id, role):
    return Principal(
        id=uuid4(),
        display_name="Run Curator",
        principal_type="user",
        roles=[],
        active_workspace=WorkspaceAccess(
            id=workspace_id,
            slug="curation-workspace",
            name="Curation Workspace",
            role=role,
        ),
    )


def _route_role_dependencies(method):
    """Return every require_workspace_* dependency on a run mutation, route-level and ``actor``."""
    route = next(
        route
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path_format == RUN_MUTATION_PATH
        and method in route.methods
    )
    return {
        dependency.call
        for dependency in route.dependant.dependencies
        if getattr(dependency.call, "__name__", "").startswith("require_workspace_")
    }


def _patch_run(db, actor, run_id, run_update):
    handler = inspect.unwrap(update_run)
    return handler(
        request=SimpleNamespace(),
        run_id=str(run_id),
        run_update=run_update,
        actor=actor,
        db=db,
    )


def _read_run(db, actor, run_id):
    handler = inspect.unwrap(get_run)
    return handler(
        request=SimpleNamespace(),
        run_id=str(run_id),
        response=Response(),
        actor=actor,
        db=db,
    )


def _delete_run(db, actor, run_id, reason=None):
    handler = inspect.unwrap(archive_run)
    # ``reason`` is passed explicitly even when it is None: unwrapping the route
    # skips FastAPI's parameter resolution, so relying on the signature default
    # would hand the handler the ``Query(...)`` object itself and audit it.
    return handler(
        request=SimpleNamespace(),
        run_id=str(run_id),
        reason=reason,
        actor=actor,
        db=db,
    )


@pytest.fixture
def workspace_enforcement(monkeypatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")


class TestRunRenameAndArchive:
    """Tests for the run rename and archive writers added for #473."""

    def test_rename_applies_fields_and_writes_an_update_audit_row(
        self,
        workspace_enforcement,
    ):
        run = _stored_run()
        db = FakeRunMutationDB(run)

        detail = _patch_run(
            db,
            _workspace_actor(run.workspace_id, "scientist"),
            run.id,
            RunUpdate.model_validate(
                {"name": "  Fed-batch 12 (corrected)  ", "description": None}
            ),
        )

        assert run.name == "Fed-batch 12 (corrected)"
        assert run.description is None
        assert run.status == "completed"
        assert detail.name == "Fed-batch 12 (corrected)"
        assert detail.id == str(run.id)
        assert db.committed is True
        assert db.refreshed == [run]

        (audit,) = db.audit_rows
        assert audit["action"] == AuditAction.UPDATE
        assert audit["target_type"] == "run"
        assert audit["target_id"] == str(run.id)
        assert audit["workspace_id"] == run.workspace_id
        assert audit["before_json"] == {
            "name": "Fed-batch 12",
            "description": "Original description",
            "status": "completed",
            "origin_ts_utc": None,
            "origin_kind": None,
        }
        assert audit["after_json"] == {
            "name": "Fed-batch 12 (corrected)",
            "description": None,
            "status": "completed",
            "origin_ts_utc": None,
            "origin_kind": None,
        }

    def test_rename_leaves_untouched_fields_alone(self, workspace_enforcement):
        run = _stored_run()
        db = FakeRunMutationDB(run)

        _patch_run(
            db,
            _workspace_actor(run.workspace_id, "scientist"),
            run.id,
            RunUpdate(name="Renamed"),
        )

        assert run.description == "Original description"

    def test_patch_restores_an_archived_run(self, workspace_enforcement):
        run = _stored_run(status="archived")
        db = FakeRunMutationDB(run)

        detail = _patch_run(
            db,
            _workspace_actor(run.workspace_id, "scientist"),
            run.id,
            RunUpdate(status="completed"),
        )

        assert run.status == "completed"
        assert detail.status == "completed"
        (audit,) = db.audit_rows
        assert audit["before_json"]["status"] == "archived"
        assert audit["after_json"]["status"] == "completed"

    def test_archive_soft_deletes_and_writes_a_delete_audit_row(
        self,
        workspace_enforcement,
    ):
        run = _stored_run()
        db = FakeRunMutationDB(run)

        result = _delete_run(
            db,
            _workspace_actor(run.workspace_id, "admin"),
            run.id,
        )

        assert result is None
        assert run.status == "archived"
        assert run.name == "Fed-batch 12"
        assert db.committed is True

        (audit,) = db.audit_rows
        assert audit["action"] == AuditAction.DELETE
        assert audit["target_type"] == "run"
        assert audit["target_id"] == str(run.id)
        assert audit["workspace_id"] == run.workspace_id
        assert audit["before_json"]["status"] == "completed"
        assert audit["after_json"]["status"] == "archived"
        assert audit["before_json"]["archive_reason"] is None
        assert audit["after_json"]["archive_reason"] is None

    def test_archive_records_the_archivers_reason_on_the_audit_event(
        self,
        workspace_enforcement,
    ):
        run = _stored_run()
        db = FakeRunMutationDB(run)

        _delete_run(
            db,
            _workspace_actor(run.workspace_id, "admin"),
            run.id,
            reason="Superseded by re-run",
        )

        (audit,) = db.audit_rows
        assert audit["after_json"]["archive_reason"] == "Superseded by re-run"
        assert audit["before_json"]["archive_reason"] is None
        assert not hasattr(run, "archive_reason")

    def test_archive_is_idempotent_without_a_second_audit_row(
        self,
        workspace_enforcement,
    ):
        run = _stored_run(status="archived")
        db = FakeRunMutationDB(run)

        result = _delete_run(
            db,
            _workspace_actor(run.workspace_id, "admin"),
            run.id,
        )

        assert result is None
        assert run.status == "archived"
        assert db.audit_rows == []
        assert db.committed is False

    @pytest.mark.parametrize("mutate", ["patch", "delete"])
    def test_a_run_outside_the_workspace_is_a_generic_404_with_no_write(
        self,
        workspace_enforcement,
        mutate,
    ):
        db = FakeRunMutationDB(None)
        actor = _workspace_actor(uuid4(), "admin")

        with pytest.raises(HTTPException) as exc_info:
            if mutate == "patch":
                _patch_run(db, actor, uuid4(), RunUpdate(name="Probe"))
            else:
                _delete_run(db, actor, uuid4())

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == {"code": "not_found"}
        assert db.audit_rows == []
        assert db.committed is False
        assert db.query_object.filter_calls == 2

    def test_a_rename_that_changes_nothing_is_not_audited(
        self,
        workspace_enforcement,
    ):
        run = _stored_run()
        db = FakeRunMutationDB(run)

        detail = _patch_run(
            db,
            _workspace_actor(run.workspace_id, "scientist"),
            run.id,
            RunUpdate(name=run.name),
        )

        assert detail.name == run.name
        assert db.audit_rows == []
        assert db.committed is False
        assert db.flushes == 0

    @pytest.mark.parametrize("mutate", ["patch", "delete"])
    def test_run_mutations_scope_the_lookup_to_the_active_workspace(
        self,
        workspace_enforcement,
        mutate,
    ):
        run = _stored_run()
        db = FakeRunMutationDB(run)
        actor = _workspace_actor(run.workspace_id, "admin")

        if mutate == "patch":
            _patch_run(db, actor, run.id, RunUpdate(name="Renamed"))
        else:
            _delete_run(db, actor, run.id)

        predicates = _compiled_predicates(db.query_object.criteria)
        assert f"runs.workspace_id = '{actor.active_workspace.id}'" in predicates
        assert f"runs.id = '{run.id}'" in predicates

    @pytest.mark.parametrize("mutate", ["patch", "delete"])
    def test_run_mutations_lock_the_row_they_are_about_to_change(
        self,
        workspace_enforcement,
        mutate,
    ):
        run = _stored_run()
        db = FakeRunMutationDB(run)
        actor = _workspace_actor(run.workspace_id, "admin")

        if mutate == "patch":
            _patch_run(db, actor, run.id, RunUpdate(name="Renamed"))
        else:
            _delete_run(db, actor, run.id)

        assert db.query_object.locked is True

    def test_reading_a_run_takes_no_row_lock(self, workspace_enforcement):
        run = _stored_run()
        db = FakeRunMutationDB(run)

        _read_run(db, _workspace_actor(run.workspace_id, "viewer"), run.id)

        assert db.query_object.locked is False

    @pytest.mark.parametrize("mutate", ["patch", "delete"])
    def test_a_malformed_run_id_is_the_same_generic_404(
        self,
        workspace_enforcement,
        mutate,
    ):
        db = FakeRunMutationDB(_stored_run())
        actor = _workspace_actor(uuid4(), "admin")

        with pytest.raises(HTTPException) as exc_info:
            if mutate == "patch":
                _patch_run(db, actor, "not-a-uuid", RunUpdate(name="Probe"))
            else:
                _delete_run(db, actor, "not-a-uuid")

        assert exc_info.value.status_code == 404
        assert exc_info.value.detail == {"code": "not_found"}
        assert db.audit_rows == []
        assert db.committed is False

    @pytest.mark.parametrize(
        ("method", "denied_role", "allowed_role"),
        [
            ("PATCH", "viewer", "scientist"),
            ("PATCH", "technician", "scientist"),
            ("DELETE", "scientist", "admin"),
        ],
    )
    def test_run_mutations_enforce_their_permission_gate(
        self,
        workspace_enforcement,
        method,
        denied_role,
        allowed_role,
    ):
        gates = _route_role_dependencies(method)
        assert len(gates) == 1, gates
        (dependency,) = gates
        assert dependency.__name__ == f"require_workspace_{allowed_role}"

        with pytest.raises(HTTPException) as exc_info:
            dependency(principal=_workspace_actor(uuid4(), denied_role))

        assert exc_info.value.status_code == 403
        assert exc_info.value.detail == {"code": "workspace_permission_denied"}

        allowed = _workspace_actor(uuid4(), allowed_role)
        assert dependency(principal=allowed) is allowed


def test_immutable_dataset_fields_have_declared_freshness_owners():
    import json
    from pathlib import Path

    ownership = json.loads((Path(__file__).parents[2] / "docs/contracts/run-data-field-ownership.json").read_text())
    schema = RunDataResponse.model_json_schema(mode="serialization")
    objects = {schema["title"]: schema, **schema.get("$defs", {})}
    fields = {name: set(model["properties"]) for name, model in objects.items() if "properties" in model}
    assert fields == {name: set(declared) for name, declared in ownership.items()}
    assert all(owner and set(owner.split("+")) <= {"run_id", "data_revision", "catalog_fingerprint", "request"}
               for declared in ownership.values() for owner in declared.values())
    assert not {"run_name", "metadata", "status", "description"} & fields["RunDataResponse"]


def test_comparison_expectations_reject_numeric_revisions_and_wrong_order():
    with pytest.raises(ValidationError, match="canonical decimal string"):
        RunComparisonRequest(
            series_representation="acquisition-v1",
            run_ids=[RUN_A_ID],
            expected_revisions=[{"run_id": RUN_A_ID, "expected_data_revision": 0}],
        )
    with pytest.raises(ValidationError, match="must match run_ids in order"):
        RunComparisonRequest(
            series_representation="acquisition-v1",
            run_ids=[RUN_A_ID, RUN_B_ID],
            expected_revisions=[
                {"run_id": RUN_B_ID, "expected_data_revision": "0"},
                {"run_id": RUN_A_ID, "expected_data_revision": "0"},
            ],
        )


def test_series_identity_tracks_scientific_meaning_and_ignores_descriptive_labels():
    from app.schemas.series import AcquisitionRead, SeriesDescriptor, SeriesView

    acquisition = AcquisitionRead(
        id=uuid4(),
        run_id=uuid4(),
        source_kind="timeseries",
        identity_status="recorded",
        native_origin={"schema_version": 1, "kind": "absolute_utc"},
    )
    descriptor = SeriesDescriptor(
        acquisition=acquisition,
        metric_id=uuid4(),
        metric_version=1,
        unit_id=uuid4(),
        unit_symbol="g/L",
        method="HPLC",
        basis="whole broth",
        catalog_fingerprint="a" * 64,
        view=SeriesView(frame="run_relative"),
    )
    renamed = descriptor.model_copy(
        update={
            "acquisition": acquisition.model_copy(
                update={
                    "instrument_label": "Probe 2",
                    "channel_label": "channel A",
                    "technical_replicate_label": "2",
                }
            )
        }
    )
    assert renamed.series_id() == descriptor.series_id()
    assert (
        SeriesDescriptor.model_validate_json(descriptor.model_dump_json()).series_id()
        == descriptor.series_id()
    )
    variants = [
        {"acquisition": acquisition.model_copy(update={"id": uuid4()})},
        {"metric_id": uuid4()},
        {"metric_version": 2},
        {"unit_id": uuid4()},
        {"method": "enzymatic"},
        {"basis": "dry mass"},
        {"catalog_fingerprint": "b" * 64},
        {"view": SeriesView(frame="absolute")},
        {
            "view": SeriesView(
                frame="anchor_relative",
                anchor_event_id=uuid4(),
                anchor_event_type="inoculation",
                anchor_ts_utc=datetime.now(timezone.utc),
            )
        },
    ]
    identities = {descriptor.model_copy(update=update).series_id() for update in variants}
    assert len(identities) == len(variants)
    assert descriptor.series_id() not in identities


@pytest.mark.integration
def test_list_runs_filters_unassigned_in_count_and_page(guarded_database, workspace_enforcement):
    from dataclasses import replace
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.api.endpoints.runs import list_runs
    from app.models.domain import Experiment, Workspace

    engine = create_engine(guarded_database.database_url)
    workspace_id, experiment_id = uuid4(), uuid4()
    selected_ids = [uuid4(), uuid4(), uuid4()]
    try:
        with Session(engine) as db:
            db.add(Workspace(id=workspace_id, slug=str(workspace_id), name="Run listing fixture"))
            db.flush()
            db.add(Experiment(id=experiment_id, workspace_id=workspace_id, name="Assigned study"))
            db.flush()
            db.add_all([
                Run(id=selected_ids[0], workspace_id=workspace_id, name="A unassigned"),
                Run(id=selected_ids[1], workspace_id=workspace_id, name="B assigned",
                    experiment_id=experiment_id),
                Run(id=selected_ids[2], workspace_id=workspace_id, name="C unassigned"),
                Run(id=uuid4(), workspace_id=workspace_id, name="D outside selection"),
            ])
            db.commit()
            filters = replace(
                TestRunEndpointsWithMocks._no_filters(), unassigned=True, ids=tuple(selected_ids)
            )
            pages = [list_runs(
                request=make_mock_request(), filters=filters, sort="name", order="asc",
                limit=1, offset=offset, actor=_workspace_actor(workspace_id, "viewer"), db=db,
            ) for offset in range(3)]
            assert [page.total for page in pages] == [2, 2, 2]
            assert [[run.id for run in page.runs] for page in pages] == [
                [str(selected_ids[0])], [str(selected_ids[2])], [],
            ]
            assert all(run.experiment_id is None for page in pages for run in page.runs)
    finally:
        engine.dispose()
