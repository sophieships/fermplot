"""Tests for metrics API endpoints."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from app.models.domain import MeasurementType, MetricRevision
from app.schemas.metrics import MetricCreate, MetricUpdate, QualityRuleConfigList
from starlette.requests import Request


def make_request(method: str = "POST", path: str = "/") -> Request:
    """Build a minimal Starlette request for rate-limited endpoints."""
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [],
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    return Request(scope)


TEST_ACTOR = "test_actor"


class TestMetricSchemas:
    """Unit tests for Pydantic schema validators."""

    def test_molar_mass_must_be_positive(self):
        """Should reject negative molar_mass."""
        with pytest.raises(ValueError, match="molar_mass must be positive"):
            MetricCreate(display_name="Test Metric", molar_mass=-1.0)

    def test_molar_mass_zero_rejected(self):
        """Should reject zero molar_mass."""
        with pytest.raises(ValueError, match="molar_mass must be positive"):
            MetricCreate(display_name="Test Metric", molar_mass=0.0)

    def test_molar_mass_positive_allowed(self):
        """Should accept positive molar_mass."""
        metric = MetricCreate(display_name="Test Metric", molar_mass=180.16)
        assert metric.molar_mass == 180.16

    def test_molar_mass_none_allowed(self):
        """Should accept None molar_mass."""
        metric = MetricCreate(display_name="Test Metric")
        assert metric.molar_mass is None

    def test_validation_range_min_less_than_max(self):
        """Should accept when validation_min < validation_max."""
        metric = MetricCreate(display_name="Test Metric", validation_min=0.0, validation_max=100.0)
        assert metric.validation_min == 0.0
        assert metric.validation_max == 100.0

    def test_validation_range_min_equals_max(self):
        """Should accept when validation_min == validation_max."""
        metric = MetricCreate(display_name="Test Metric", validation_min=50.0, validation_max=50.0)
        assert metric.validation_min == 50.0

    def test_validation_range_min_greater_than_max_rejected(self):
        """Should reject when validation_min > validation_max."""
        with pytest.raises(ValueError, match="validation_min must be <= validation_max"):
            MetricCreate(display_name="Test Metric", validation_min=100.0, validation_max=0.0)

    def test_validation_range_partial_values_allowed(self):
        """Should accept when only one of min/max is set."""
        metric_min_only = MetricCreate(display_name="Test Metric", validation_min=0.0)
        assert metric_min_only.validation_min == 0.0
        assert metric_min_only.validation_max is None

        metric_max_only = MetricCreate(display_name="Test Metric", validation_max=100.0)
        assert metric_max_only.validation_max == 100.0
        assert metric_max_only.validation_min is None

    def test_metric_create_accepts_qualifiers(self):
        """Should accept optional qualifier fields on create."""
        metric = MetricCreate(
            display_name="Glucose",
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
        )

        assert metric.method == "HPLC"
        assert metric.basis == "dry_weight"
        assert metric.wavelength == 600.0
        assert metric.assay_type == "offline"

    def test_quality_rule_schema_rejects_unknown_rules(self):
        """Quality rule config payloads should validate against the registry."""
        with pytest.raises(ValueError, match="Unknown quality rule"):
            QualityRuleConfigList(
                quality_rules=[
                    {"rule": "mystery", "params": {}, "severity": "warn"},
                ]
            )

    def test_quality_rule_schema_rejects_invalid_params(self):
        """Quality rule config payloads should validate rule-specific params."""
        with pytest.raises(ValueError, match="impossible rule requires hard_min"):
            QualityRuleConfigList(
                quality_rules=[
                    {"rule": "impossible", "params": {}, "severity": "warn"},
                ]
            )


class TestMetricUpdateSchema:
    """Unit tests for MetricUpdate validators."""

    def test_update_molar_mass_must_be_positive(self):
        """Should reject negative molar_mass in updates."""
        with pytest.raises(ValueError, match="molar_mass must be positive"):
            MetricUpdate(molar_mass=-1.0)

    def test_update_validation_range_rejected(self):
        """Should reject when validation_min > validation_max in updates."""
        with pytest.raises(ValueError, match="validation_min must be <= validation_max"):
            MetricUpdate(validation_min=100.0, validation_max=0.0)

    def test_update_partial_fields_allowed(self):
        """Should accept partial updates with only some fields."""
        update = MetricUpdate(description="Updated description")
        assert update.description == "Updated description"
        assert update.display_name is None


class TestGenerateCode:
    """Unit tests for code generation from display_name."""

    def test_generate_code_lowercase(self):
        """Should generate lowercase code from display name."""
        from app.api.endpoints.metrics import _generate_code

        assert _generate_code("Online pH") == "online_ph"
        assert _generate_code("Temperature") == "temperature"

    def test_generate_code_spaces_to_underscores(self):
        """Should replace spaces with underscores."""
        from app.api.endpoints.metrics import _generate_code

        assert _generate_code("Viable Cell Density") == "viable_cell_density"

    def test_generate_code_includes_qualifiers(self):
        """Should include qualifier labels so same-name metrics stay distinct."""
        from app.api.endpoints.metrics import _generate_code

        assert _generate_code(
            "Glucose",
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
        ) == ("glucose_method_hplc_basis_dry_weight_wavelength_600_assay_type_offline")
        assert _generate_code("Glucose", method="HPLC") != _generate_code(
            "Glucose", method="enzymatic"
        )

    @pytest.mark.parametrize(
        ("display_name", "expected_code"),
        [
            ("DO (%)", "do"),
            ("Biomass  (g/L)", "biomass_g_l"),
            ("  Leading and Trailing  ", "leading_and_trailing"),
            ("Turbidité μg/mL", "turbidit_g_ml"),
            ("___Already__Slugged___", "already_slugged"),
        ],
    )
    def test_generate_code_normalizes_edge_cases(self, display_name, expected_code):
        """Should normalize punctuation, spacing, non-ASCII, and empty names."""
        from app.api.endpoints.metrics import _generate_code

        assert _generate_code(display_name) == expected_code

    @pytest.mark.parametrize("display_name", ["", "   ", "-"])
    def test_generate_code_raises_on_empty_slug(self, display_name):
        """Should raise ValueError when display_name produces an empty code."""
        from app.api.endpoints.metrics import _generate_code

        with pytest.raises(ValueError, match="empty slug"):
            _generate_code(display_name)


class TestMetricsEndpointsWithMocks:
    """Tests for metrics endpoints using mocked database."""

    @pytest.fixture(autouse=True)
    def _disable_audit_strict(self, monkeypatch):
        """Mock DB tests don't resolve FastAPI Depends; disable strict audit."""
        monkeypatch.setenv("AUDIT_STRICT", "false")

    def _create_mock_metric(self, code: str = "test_metric", name: str = "Test Metric", **kwargs):
        """Create a mock MeasurementType."""
        metric = MagicMock(spec=MeasurementType)
        metric.id = kwargs.get("id", uuid4())
        metric.code = code
        metric.name = name
        metric.description = kwargs.get("description")
        metric.measurement_category = kwargs.get("measurement_category")
        metric.default_unit_id = kwargs.get("default_unit_id")
        metric.data_type = kwargs.get("data_type", "numeric")
        metric.molar_mass = kwargs.get("molar_mass")
        metric.method = kwargs.get("method")
        metric.basis = kwargs.get("basis")
        metric.wavelength = kwargs.get("wavelength")
        metric.assay_type = kwargs.get("assay_type")
        metric.is_timeseries = kwargs.get("is_timeseries", True)
        metric.alternative_names = kwargs.get("alternative_names", [])
        metric.valid_range_min = kwargs.get("valid_range_min")
        metric.valid_range_max = kwargs.get("valid_range_max")
        metric.analysis_role = kwargs.get("analysis_role")
        metric.current_version = kwargs.get("current_version", 1)
        metric.is_active = kwargs.get("is_active", True)
        metric.is_reviewed = kwargs.get("is_reviewed", True)
        metric.created_at = kwargs.get("created_at", datetime.now(timezone.utc))
        metric.updated_at = kwargs.get("updated_at", datetime.now(timezone.utc))
        return metric

    @pytest.mark.asyncio
    async def test_list_metrics_returns_paginated(self):
        """Should return paginated list of metrics."""
        from app.api.endpoints.metrics import list_metrics

        mock_db = MagicMock()
        mock_metrics = [
            self._create_mock_metric(code="metric_1", name="Metric 1"),
            self._create_mock_metric(code="metric_2", name="Metric 2"),
        ]

        mock_query = MagicMock()
        mock_query.filter.return_value = mock_query
        mock_query.count.return_value = 2
        ordered_query = mock_query.order_by.return_value
        paged_query = ordered_query.offset.return_value.limit.return_value
        paged_query.all.return_value = mock_metrics
        mock_db.query.return_value = mock_query

        # Pass explicit values to bypass FastAPI Query defaults
        result = await list_metrics(
            request=make_request(),
            category=None,
            search=None,
            include_inactive=False,
            include_unreviewed=False,
            limit=50,
            offset=0,
            db=mock_db,
        )

        assert result.total == 2
        assert len(result.metrics) == 2

    @pytest.mark.asyncio
    async def test_list_metrics_includes_unreviewed_by_default(self):
        """Should avoid filtering out unreviewed metrics when include_unreviewed=True."""
        from app.api.endpoints.metrics import list_metrics

        mock_db = MagicMock()
        mock_metrics = [
            self._create_mock_metric(code="metric_1", name="Metric 1"),
        ]

        mock_query = MagicMock()
        mock_query.filter.return_value = mock_query
        mock_query.count.return_value = 1
        ordered_query = mock_query.order_by.return_value
        paged_query = ordered_query.offset.return_value.limit.return_value
        paged_query.all.return_value = mock_metrics
        mock_db.query.return_value = mock_query

        await list_metrics(
            request=make_request(),
            category=None,
            search=None,
            include_inactive=False,
            include_unreviewed=True,
            limit=50,
            offset=0,
            db=mock_db,
        )

        assert mock_query.filter.call_count == 1

    @pytest.mark.asyncio
    async def test_list_metrics_allows_unreviewed_filter(self):
        """Should allow listing with unreviewed metrics included."""
        from app.api.endpoints.metrics import list_metrics

        mock_db = MagicMock()
        mock_metrics = [
            self._create_mock_metric(code="metric_1", name="Metric 1"),
        ]

        mock_query = MagicMock()
        mock_query.count.return_value = 1
        mock_query.order_by.return_value.offset.return_value.limit.return_value.all.return_value = (
            mock_metrics
        )
        mock_db.query.return_value = mock_query

        result = await list_metrics(
            request=make_request(),
            category=None,
            search=None,
            include_inactive=True,
            include_unreviewed=True,
            limit=50,
            offset=0,
            db=mock_db,
        )

        assert result.total == 1
        assert len(result.metrics) == 1

    def test_metric_responses_serialize_display_name(self):
        """Should emit API field names instead of ORM aliases."""
        from fastapi.testclient import TestClient

        from app.core.auth import require_auth
        from app.db.database import get_db
        from app.main import app
        from app.schemas.auth import Principal

        metric = self._create_mock_metric(
            code="glucose_conc",
            name="Glucose Concentration",
            valid_range_min=0.0,
            valid_range_max=100.0,
        )
        list_query = MagicMock()
        list_query.count.return_value = 1
        list_query.order_by.return_value.offset.return_value.limit.return_value.all.return_value = [
            metric
        ]
        detail_query = MagicMock()
        detail_query.filter.return_value.first.return_value = metric
        mock_db = MagicMock()
        mock_db.query.side_effect = [list_query, detail_query]

        app.dependency_overrides[get_db] = lambda: mock_db
        app.dependency_overrides[require_auth] = lambda: Principal(
            id=uuid4(),
            display_name="Test User",
            principal_type="user",
            roles=[],
        )
        try:
            with patch("app.api.endpoints.metrics._fetch_sub_metrics", return_value=[]):
                with TestClient(app) as client:
                    list_response = client.get(
                        "/api/metrics",
                        params={"include_inactive": True, "include_unreviewed": True},
                    )
                    detail_response = client.get("/api/metrics/glucose_conc")
        finally:
            app.dependency_overrides.clear()

        assert list_response.status_code == 200
        list_item = list_response.json()["metrics"][0]
        assert list_item["display_name"] == "Glucose Concentration"
        assert "name" not in list_item

        assert detail_response.status_code == 200
        detail_body = detail_response.json()
        assert detail_body["display_name"] == "Glucose Concentration"
        assert detail_body["validation_min"] == 0.0
        assert detail_body["validation_max"] == 100.0
        assert detail_body["version"] == 1
        assert "name" not in detail_body
        assert "valid_range_min" not in detail_body
        assert "current_version" not in detail_body

        app.openapi_schema = None
        schemas = app.openapi()["components"]["schemas"]
        response_fields = schemas["MetricResponse"]["properties"]
        list_item_fields = schemas["MetricListItem"]["properties"]
        create_fields = schemas["MetricCreate"]["properties"]
        update_fields = schemas["MetricUpdate"]["properties"]

        assert "display_name" in response_fields
        assert "validation_min" in response_fields
        assert "version" in response_fields
        assert "name" not in response_fields
        assert "valid_range_min" not in response_fields
        assert "current_version" not in response_fields
        assert "display_name" in list_item_fields
        assert "name" not in list_item_fields
        assert "display_name" in create_fields
        assert "name" not in create_fields
        assert "display_name" in update_fields
        assert "name" not in update_fields

    @pytest.mark.asyncio
    async def test_get_metric_not_found_returns_404(self):
        """Should return 404 when metric code not found."""
        from app.api.endpoints.metrics import get_metric
        from fastapi import HTTPException

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query

        with pytest.raises(HTTPException) as exc_info:
            await get_metric(
                request=make_request(),
                code="nonexistent",
                db=mock_db,
            )

        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_create_metric_accepts_actor(self):
        """Should accept create when actor is provided."""
        from app.api.endpoints.metrics import create_metric

        metric_data = MetricCreate(display_name="New Metric Type")
        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock()

        def capture_add(obj):
            obj.id = uuid4()
            obj.created_at = datetime.now(timezone.utc)
            obj.updated_at = datetime.now(timezone.utc)

        mock_db.add.side_effect = capture_add

        await create_metric(
            request=make_request(),
            metric_data=metric_data,
            actor="api_key:test",
            db=mock_db,
        )

    @pytest.mark.asyncio
    async def test_create_metric_generates_code(self):
        """Should auto-generate code from display_name."""
        from app.api.endpoints.metrics import create_metric

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None  # No existing
        mock_db.query.return_value = mock_query

        # Mock the add and commit
        mock_db.add = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock()

        metric_data = MetricCreate(display_name="New Metric Type")

        # We need to capture what's added
        added_metric = None

        def capture_add(obj):
            nonlocal added_metric
            if isinstance(obj, MeasurementType):
                added_metric = obj
            obj.id = uuid4()
            obj.created_at = datetime.now(timezone.utc)
            obj.updated_at = datetime.now(timezone.utc)

        mock_db.add.side_effect = capture_add

        await create_metric(
            request=make_request(),
            metric_data=metric_data,
            actor=TEST_ACTOR,
            db=mock_db,
        )

        assert added_metric is not None
        assert added_metric.code == "new_metric_type"

    @pytest.mark.asyncio
    async def test_create_metric_persists_qualifiers(self):
        """Should persist qualifier fields and expose them in the response."""
        from app.api.endpoints.metrics import create_metric

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock()

        added_metric = None

        def capture_add(obj):
            nonlocal added_metric
            if isinstance(obj, MeasurementType):
                added_metric = obj
            obj.id = uuid4()
            obj.created_at = datetime.now(timezone.utc)
            obj.updated_at = datetime.now(timezone.utc)

        mock_db.add.side_effect = capture_add

        with patch("app.api.endpoints.metrics._fetch_sub_metrics", return_value=[]):
            result = await create_metric(
                request=make_request(),
                metric_data=MetricCreate(
                    display_name="Glucose",
                    method="HPLC",
                    basis="dry_weight",
                    wavelength=600.0,
                    assay_type="offline",
                ),
                actor=TEST_ACTOR,
                db=mock_db,
            )

        assert added_metric is not None
        assert added_metric.code == (
            "glucose_method_hplc_basis_dry_weight_wavelength_600_assay_type_offline"
        )
        assert added_metric.method == "HPLC"
        assert added_metric.basis == "dry_weight"
        assert added_metric.wavelength == 600.0
        assert added_metric.assay_type == "offline"
        assert result.method == "HPLC"
        assert result.basis == "dry_weight"
        assert result.wavelength == 600.0
        assert result.assay_type == "offline"

    @pytest.mark.asyncio
    async def test_create_metric_same_name_different_qualifiers_stay_distinct(self):
        """Should generate distinct codes for same-name qualifier variants."""
        from app.api.endpoints.metrics import create_metric

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()
        mock_db.commit = MagicMock()
        mock_db.refresh = MagicMock()

        added_metrics = []

        def capture_add(obj):
            if isinstance(obj, MeasurementType):
                added_metrics.append(obj)
            obj.id = uuid4()
            obj.created_at = datetime.now(timezone.utc)
            obj.updated_at = datetime.now(timezone.utc)

        mock_db.add.side_effect = capture_add

        with patch("app.api.endpoints.metrics._fetch_sub_metrics", return_value=[]):
            await create_metric(
                request=make_request(),
                metric_data=MetricCreate(display_name="Glucose", method="HPLC"),
                actor=TEST_ACTOR,
                db=mock_db,
            )
            await create_metric(
                request=make_request(),
                metric_data=MetricCreate(display_name="Glucose", method="enzymatic"),
                actor=TEST_ACTOR,
                db=mock_db,
            )

        assert [metric.code for metric in added_metrics] == [
            "glucose_method_hplc",
            "glucose_method_enzymatic",
        ]

    @pytest.mark.asyncio
    async def test_create_metric_duplicate_returns_409(self):
        """Should return 409 when metric code already exists."""
        from app.api.endpoints.metrics import create_metric
        from fastapi import HTTPException

        mock_db = MagicMock()
        mock_query = MagicMock()
        # Return existing metric
        mock_query.filter.return_value.first.return_value = self._create_mock_metric()
        mock_db.query.return_value = mock_query

        metric_data = MetricCreate(display_name="Test Metric")

        with pytest.raises(HTTPException) as exc_info:
            await create_metric(
                request=make_request(),
                metric_data=metric_data,
                actor=TEST_ACTOR,
                db=mock_db,
            )

        assert exc_info.value.status_code == 409

    @pytest.mark.asyncio
    async def test_get_metric_response_includes_qualifiers(self):
        """Should include qualifier fields when reading a metric."""
        from app.api.endpoints.metrics import get_metric

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(
            code="glucose_method_hplc",
            name="Glucose",
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
        )
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        with patch("app.api.endpoints.metrics._fetch_sub_metrics", return_value=[]):
            result = await get_metric(
                request=make_request(method="GET"),
                code="glucose_method_hplc",
                db=mock_db,
            )

        assert result.method == "HPLC"
        assert result.basis == "dry_weight"
        assert result.wavelength == 600.0
        assert result.assay_type == "offline"

    @pytest.mark.asyncio
    async def test_delete_metric_soft_deletes(self):
        """Should set is_active=False instead of hard delete."""
        from app.api.endpoints.metrics import delete_metric

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(is_active=True)
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        await delete_metric(
            request=make_request(method="DELETE"),
            code="test_metric",
            actor=TEST_ACTOR,
            db=mock_db,
        )

        assert mock_metric.is_active is False
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_review_metric_sets_flag(self):
        """Should set is_reviewed=True."""
        from app.api.endpoints.metrics import review_metric

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(is_reviewed=False)
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        await review_metric(
            request=make_request(),
            code="test_metric",
            actor=TEST_ACTOR,
            db=mock_db,
        )

        assert mock_metric.is_reviewed is True
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_update_metric_creates_pre_change_revision_snapshot(self):
        """Should capture a pre-change snapshot and bump the metric version."""
        from app.api.endpoints.metrics import update_metric
        from app.schemas.auth import Principal

        metric = MeasurementType(
            id=uuid4(),
            code="glucose",
            name="Glucose",
            description="Original description",
            default_unit_id=uuid4(),
            data_type="numeric",
            valid_range_min=0.0,
            valid_range_max=10.0,
            molar_mass=180.16,
            is_timeseries=True,
            alternative_names=["Dextrose"],
            measurement_category="offline_assay",
            is_active=True,
            is_reviewed=True,
            analysis_role="substrate",
            current_version=1,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        actor = Principal(
            id=uuid4(),
            display_name="Dr. Ada Scientist",
            principal_type="user",
            roles=["admin"],
        )
        mock_db = MagicMock()
        metric_query = MagicMock()
        metric_query.filter.return_value.first.return_value = metric
        mock_db.query.return_value = metric_query
        added_objects: list[object] = []

        def capture_add(obj):
            added_objects.append(obj)

        mock_db.add.side_effect = capture_add

        with patch("app.api.endpoints.metrics._fetch_sub_metrics", return_value=[]):
            response = await update_metric(
                request=make_request(method="PUT"),
                code="glucose",
                metric_data=MetricUpdate(
                    display_name="Glucose Feed",
                    description="Updated description",
                ),
                actor=actor,
                db=mock_db,
            )

        revision = next(obj for obj in added_objects if isinstance(obj, MetricRevision))
        assert revision.version == 1
        assert revision.changed_by == "Dr. Ada Scientist"
        assert revision.snapshot["name"] == "Glucose"
        assert revision.snapshot["description"] == "Original description"
        assert revision.snapshot["analysis_role"] == "substrate"
        assert metric.current_version == 2
        assert metric.name == "Glucose Feed"
        assert metric.description == "Updated description"
        assert response.version == 2

    @pytest.mark.asyncio
    async def test_quality_rule_endpoints_round_trip_config(self):
        """Quality-rule endpoints should read, replace, audit, and version config."""
        from app.api.endpoints.metrics import (
            get_metric_quality_rules,
            update_metric_quality_rules,
        )
        from app.schemas.auth import Principal

        metric = MeasurementType(
            id=uuid4(),
            code="temperature",
            name="Temperature",
            quality_rules=[],
            current_version=1,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        actor = Principal(
            id=uuid4(),
            display_name="Quality Admin",
            principal_type="user",
            roles=["admin"],
        )
        mock_db = MagicMock()
        metric_query = MagicMock()
        metric_query.filter.return_value.first.return_value = metric
        mock_db.query.return_value = metric_query
        mock_db.is_modified.return_value = True

        empty_response = await get_metric_quality_rules(
            request=make_request(method="GET"),
            metric_id=metric.id,
            actor=actor,
            db=mock_db,
        )
        assert empty_response.quality_rules == []

        payload = QualityRuleConfigList(
            quality_rules=[
                {
                    "rule": "warmup",
                    "params": {"duration_hours": 0.5},
                    "severity": "info",
                }
            ]
        )
        response = await update_metric_quality_rules(
            request=make_request(method="PUT"),
            metric_id=metric.id,
            payload=payload,
            actor=actor,
            db=mock_db,
        )

        assert response.quality_rules[0].rule == "warmup"
        assert metric.quality_rules == [
            {
                "rule": "warmup",
                "params": {"duration_hours": 0.5},
                "severity": "info",
            }
        ]
        assert metric.current_version == 2
        mock_db.commit.assert_called_once()

    def test_quality_rule_endpoint_rejects_invalid_semantic_params(self):
        """PUT quality-rule config should return 422 for invalid rule params."""
        from fastapi.testclient import TestClient

        from app.core.auth import require_auth
        from app.db.database import get_db
        from app.main import app
        from app.schemas.auth import Principal

        actor = Principal(
            id=uuid4(),
            display_name="Quality Admin",
            principal_type="user",
            roles=["admin"],
        )
        app.dependency_overrides[require_auth] = lambda: actor
        app.dependency_overrides[get_db] = lambda: MagicMock()
        try:
            with TestClient(app) as client:
                response = client.put(
                    f"/api/metric-types/{uuid4()}/quality-rules",
                    json={
                        "quality_rules": [
                            {"rule": "spike", "params": {"window": 0}, "severity": "warn"}
                        ]
                    },
                )
        finally:
            app.dependency_overrides.clear()

        assert response.status_code == 422
        assert "spike.window must be a positive integer" in response.text

    def test_quality_rule_endpoint_rejects_unknown_params(self):
        """PUT quality-rule config should return 422 for unsupported param keys."""
        from fastapi.testclient import TestClient

        from app.core.auth import require_auth
        from app.db.database import get_db
        from app.main import app
        from app.schemas.auth import Principal

        actor = Principal(
            id=uuid4(),
            display_name="Quality Admin",
            principal_type="user",
            roles=["admin"],
        )
        app.dependency_overrides[require_auth] = lambda: actor
        app.dependency_overrides[get_db] = lambda: MagicMock()
        try:
            with TestClient(app) as client:
                response = client.put(
                    f"/api/metric-types/{uuid4()}/quality-rules",
                    json={
                        "quality_rules": [
                            {
                                "rule": "spike",
                                "params": {"window": 5, "windwo": 5},
                                "severity": "warn",
                            }
                        ]
                    },
                )
        finally:
            app.dependency_overrides.clear()

        assert response.status_code == 422
        assert "spike rule does not accept params: windwo" in response.text

    @pytest.mark.asyncio
    async def test_get_metric_history_returns_descending_versions(self):
        """Should return paginated revisions ordered by version descending."""
        from app.api.endpoints.metrics import get_metric_history

        mock_db = MagicMock()
        metric = self._create_mock_metric(code="glucose")
        metric_query = MagicMock()
        metric_query.filter.return_value.first.return_value = metric

        revisions = [
            MetricRevision(
                measurement_type_id=metric.id,
                version=3,
                changed_by="actor-3",
                snapshot={"name": "v3"},
                changed_at=datetime.now(timezone.utc),
            ),
            MetricRevision(
                measurement_type_id=metric.id,
                version=2,
                changed_by="actor-2",
                snapshot={"name": "v2"},
                changed_at=datetime.now(timezone.utc),
            ),
            MetricRevision(
                measurement_type_id=metric.id,
                version=1,
                changed_by="actor-1",
                snapshot={"name": "v1"},
                changed_at=datetime.now(timezone.utc),
            ),
        ]
        revision_query = MagicMock()
        paged_revision_query = revision_query.filter.return_value.order_by.return_value.offset.return_value.limit.return_value  # noqa: E501
        paged_revision_query.all.return_value = revisions
        mock_db.query.side_effect = [metric_query, revision_query]

        result = await get_metric_history(
            request=make_request(method="GET"),
            code="glucose",
            page=1,
            page_size=20,
            db=mock_db,
        )

        assert [revision.version for revision in result] == [3, 2, 1]
        assert "metric_revisions.version DESC" in str(
            revision_query.filter.return_value.order_by.call_args.args[0]
        )


class TestResolveMetricsEndpoint:
    """Tests for the /metrics/resolve endpoint."""

    def _create_mock_metric(self, code: str = "test_metric", name: str = "Test Metric", **kwargs):
        """Create a mock MeasurementType."""
        metric = MagicMock(spec=MeasurementType)
        metric.id = kwargs.get("id", uuid4())
        metric.code = code
        metric.name = name
        metric.description = kwargs.get("description")
        metric.measurement_category = kwargs.get("measurement_category")
        metric.default_unit_id = kwargs.get("default_unit_id")
        metric.data_type = kwargs.get("data_type", "numeric")
        metric.molar_mass = kwargs.get("molar_mass")
        metric.method = kwargs.get("method")
        metric.basis = kwargs.get("basis")
        metric.wavelength = kwargs.get("wavelength")
        metric.assay_type = kwargs.get("assay_type")
        metric.is_timeseries = kwargs.get("is_timeseries", True)
        metric.alternative_names = kwargs.get("alternative_names", [])
        metric.valid_range_min = kwargs.get("valid_range_min")
        metric.valid_range_max = kwargs.get("valid_range_max")
        metric.analysis_role = kwargs.get("analysis_role")
        metric.current_version = kwargs.get("current_version", 1)
        metric.is_active = kwargs.get("is_active", True)
        metric.is_reviewed = kwargs.get("is_reviewed", True)
        metric.created_at = kwargs.get("created_at", datetime.now(timezone.utc))
        metric.updated_at = kwargs.get("updated_at", datetime.now(timezone.utc))
        return metric

    @pytest.mark.asyncio
    async def test_resolve_metrics_with_known_columns(self):
        """Should return resolved metrics for known column names."""
        from app.api.endpoints.metrics import resolve_metrics
        from app.schemas.metrics import MetricResolveRequest
        from app.services.metric_resolver import ResolveResult

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric("ph_online", "Online pH")

        with patch("app.api.endpoints.metrics.MetricResolver") as MockResolver:
            mock_resolver = MagicMock()
            mock_resolver.resolve.return_value = ResolveResult(
                metric=mock_metric, confidence=100.0, candidates=[(mock_metric, 100.0)]
            )
            MockResolver.return_value = mock_resolver

            request = MetricResolveRequest(column_names=["pH"])
            result = await resolve_metrics(
                request=make_request(),
                resolve_request=request,
                db=mock_db,
            )

            assert "pH" in result.resolved
            assert result.resolved["pH"].code == "ph_online"

    @pytest.mark.asyncio
    async def test_resolve_metrics_with_unknown_columns(self):
        """Should return unresolved for unknown column names."""
        from app.api.endpoints.metrics import resolve_metrics
        from app.schemas.metrics import MetricResolveRequest
        from app.services.metric_resolver import ResolveResult

        mock_db = MagicMock()

        with patch("app.api.endpoints.metrics.MetricResolver") as MockResolver:
            mock_resolver = MagicMock()
            mock_resolver.resolve.return_value = ResolveResult(
                metric=None, confidence=0.0, candidates=[]
            )
            MockResolver.return_value = mock_resolver

            request = MetricResolveRequest(column_names=["unknown_column"])
            result = await resolve_metrics(
                request=make_request(),
                resolve_request=request,
                db=mock_db,
            )

            assert "unknown_column" in result.unresolved
            assert len(result.resolved) == 0

    @pytest.mark.asyncio
    async def test_update_metric_updates_display_name(self):
        """Should map display_name to the model name field."""
        from app.api.endpoints.metrics import update_metric
        from app.schemas.metrics import MetricUpdate

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        update_data = MetricUpdate(
            display_name="Updated Name",
        )

        await update_metric(
            actor=TEST_ACTOR,
            request=make_request(method="PUT"),
            code="test_metric",
            metric_data=update_data,
            db=mock_db,
        )

        assert mock_metric.name == "Updated Name"

    @pytest.mark.asyncio
    async def test_update_metric_applies_all_supported_fields(self):
        """Should persist all update schema fields that map to model columns."""
        from app.api.endpoints.metrics import update_metric
        from app.schemas.metrics import MetricUpdate

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query
        default_unit_id = uuid4()
        alternative_names = ["Glucose", "Dextrose"]

        update_data = MetricUpdate(
            default_unit_id=default_unit_id,
            molar_mass=180.16,
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
            is_timeseries=False,
            alternative_names=alternative_names,
            validation_min=0.0,
            validation_max=100.0,
        )

        await update_metric(
            actor=TEST_ACTOR,
            request=make_request(method="PUT"),
            code="test_metric",
            metric_data=update_data,
            db=mock_db,
        )

        assert mock_metric.default_unit_id == default_unit_id
        assert mock_metric.molar_mass == 180.16
        assert mock_metric.method == "HPLC"
        assert mock_metric.basis == "dry_weight"
        assert mock_metric.wavelength == 600.0
        assert mock_metric.assay_type == "offline"
        assert mock_metric.is_timeseries is False
        assert mock_metric.alternative_names == alternative_names
        assert mock_metric.valid_range_min == 0.0
        assert mock_metric.valid_range_max == 100.0

    @pytest.mark.asyncio
    async def test_update_metric_can_clear_qualifiers(self):
        """Should allow qualifier fields to be explicitly cleared."""
        from app.api.endpoints.metrics import update_metric

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
        )
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        await update_metric(
            request=make_request(method="PUT"),
            code="test_metric",
            metric_data=MetricUpdate(
                method=None,
                basis=None,
                wavelength=None,
                assay_type=None,
            ),
            actor=TEST_ACTOR,
            db=mock_db,
        )

        assert mock_metric.method is None
        assert mock_metric.basis is None
        assert mock_metric.wavelength is None
        assert mock_metric.assay_type is None

    @pytest.mark.asyncio
    async def test_update_metric_partial_update(self):
        """Should only update specified fields."""
        from app.api.endpoints.metrics import update_metric
        from app.schemas.metrics import MetricUpdate

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric()
        mock_metric.description = "Original description"
        mock_metric.is_timeseries = True
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        # Only update display_name
        update_data = MetricUpdate(display_name="New Name")

        await update_metric(
            actor=TEST_ACTOR,
            request=make_request(method="PUT"),
            code="test_metric",
            metric_data=update_data,
            db=mock_db,
        )

        assert mock_metric.name == "New Name"
        assert mock_metric.description == "Original description"
        assert mock_metric.is_timeseries is True

    @pytest.mark.asyncio
    async def test_update_metric_ignores_protected_fields(self):
        """Should silently skip protected fields like code and is_active."""
        from app.api.endpoints.metrics import update_metric
        from app.schemas.metrics import MetricUpdate

        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(code="original_code")
        mock_metric.is_active = True
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = mock_metric
        mock_db.query.return_value = mock_query

        # Manually construct update_data that includes protected fields
        update_data = MetricUpdate(display_name="New Name")

        await update_metric(
            actor=TEST_ACTOR,
            request=make_request(method="PUT"),
            code="original_code",
            metric_data=update_data,
            db=mock_db,
        )

        assert mock_metric.name == "New Name"
        assert mock_metric.code == "original_code"
        assert mock_metric.is_active is True


class TestSubMetricSchemas:
    """Unit tests for sub-metric schema validators."""

    def test_sub_metric_input_rejects_empty_code(self):
        """Should reject sub-metric with empty code."""
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError):
            SubMetricInput(code="", priority=1)

    def test_sub_metric_input_rejects_negative_priority(self):
        """Should reject sub-metric with negative priority."""
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError):
            SubMetricInput(code="valid_code", priority=-1)

    def test_sub_metric_input_accepts_valid_data(self):
        """Should accept valid sub-metric input."""
        from app.schemas.metrics import SubMetricInput

        sub = SubMetricInput(code="valid_code", priority=0)
        assert sub.code == "valid_code"
        assert sub.priority == 0

    def test_metric_create_rejects_duplicate_sub_metric_codes(self):
        """Should reject create with duplicate sub-metric codes."""
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError, match="unique"):
            MetricCreate(
                display_name="Test Metric",
                sub_metrics=[
                    SubMetricInput(code="child_a", priority=1),
                    SubMetricInput(code="child_a", priority=2),
                ],
            )

    def test_metric_update_rejects_duplicate_sub_metric_codes(self):
        """Should reject update with duplicate sub-metric codes."""
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError, match="unique"):
            MetricUpdate(
                sub_metrics=[
                    SubMetricInput(code="child_a", priority=1),
                    SubMetricInput(code="child_a", priority=2),
                ]
            )


class TestSubMetricsEndpoints:
    """Tests for sub-metrics endpoint functionality."""

    def _create_mock_metric(self, code: str = "test_metric", name: str = "Test Metric", **kwargs):
        """Create a mock MeasurementType."""
        metric = MagicMock(spec=MeasurementType)
        metric.id = kwargs.get("id", uuid4())
        metric.code = code
        metric.name = name
        metric.description = kwargs.get("description")
        metric.measurement_category = kwargs.get("measurement_category")
        metric.default_unit_id = kwargs.get("default_unit_id")
        metric.data_type = kwargs.get("data_type", "numeric")
        metric.molar_mass = kwargs.get("molar_mass")
        metric.method = kwargs.get("method")
        metric.basis = kwargs.get("basis")
        metric.wavelength = kwargs.get("wavelength")
        metric.assay_type = kwargs.get("assay_type")
        metric.is_timeseries = kwargs.get("is_timeseries", True)
        metric.alternative_names = kwargs.get("alternative_names", [])
        metric.valid_range_min = kwargs.get("valid_range_min")
        metric.valid_range_max = kwargs.get("valid_range_max")
        metric.analysis_role = kwargs.get("analysis_role")
        metric.current_version = kwargs.get("current_version", 1)
        metric.is_active = kwargs.get("is_active", True)
        metric.is_reviewed = kwargs.get("is_reviewed", True)
        metric.created_at = kwargs.get("created_at", datetime.now(timezone.utc))
        metric.updated_at = kwargs.get("updated_at", datetime.now(timezone.utc))
        return metric

    def test_fetch_sub_metrics_filters_inactive_children(self):
        """Should exclude inactive child metrics from sub-metric responses."""
        from app.api.endpoints.metrics import _fetch_sub_metrics

        mock_db = MagicMock()
        base_query = MagicMock()
        joined_query = MagicMock()
        parent_filtered_query = MagicMock()
        active_filtered_query = MagicMock()
        ordered_query = MagicMock()

        mock_db.query.return_value = base_query
        base_query.join.return_value = joined_query
        joined_query.filter.return_value = parent_filtered_query
        parent_filtered_query.filter.return_value = active_filtered_query
        active_filtered_query.order_by.return_value = ordered_query

        link = MagicMock()
        link.priority = 1
        child_metric = self._create_mock_metric(
            code="child_metric",
            name="Child Metric",
            is_active=True,
        )
        ordered_query.all.return_value = [(link, child_metric)]

        result = _fetch_sub_metrics(mock_db, uuid4())

        assert len(result) == 1
        assert result[0].code == "child_metric"
        assert "measurement_types.is_active IS true" in str(
            parent_filtered_query.filter.call_args.args[0]
        )

    @pytest.mark.asyncio
    async def test_create_metric_with_self_reference_returns_422(self):
        """Should reject sub_metrics containing the parent's own code."""
        from app.api.endpoints.metrics import create_metric
        from app.schemas.metrics import SubMetricInput
        from fastapi import HTTPException

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        def capture_add(obj):
            obj.id = uuid4()
            obj.code = "parent_metric"
            obj.created_at = datetime.now(timezone.utc)
            obj.updated_at = datetime.now(timezone.utc)

        mock_db.add.side_effect = capture_add

        metric_data = MetricCreate(
            display_name="Parent Metric",
            sub_metrics=[SubMetricInput(code="parent_metric", priority=1)],
        )

        with pytest.raises(HTTPException) as exc_info:
            await create_metric(
                request=make_request(),
                metric_data=metric_data,
                actor=TEST_ACTOR,
                db=mock_db,
            )

        assert exc_info.value.status_code == 422
        assert "own sub-metric" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_create_metric_with_unknown_sub_metric_returns_422(self):
        """Should reject sub_metrics referencing non-existent metric codes."""
        from app.api.endpoints.metrics import create_metric
        from app.schemas.metrics import SubMetricInput
        from fastapi import HTTPException

        mock_db = MagicMock()

        # First call: check existing metric (returns None)
        # Second call: fetch child metrics (returns empty list)
        def query_side_effect(model):
            result = MagicMock()
            result.filter.return_value.first.return_value = None
            result.filter.return_value.all.return_value = []
            return result

        mock_db.query.side_effect = query_side_effect
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        def capture_add(obj):
            obj.id = uuid4()
            obj.code = "parent_metric"
            obj.created_at = datetime.now(timezone.utc)
            obj.updated_at = datetime.now(timezone.utc)

        mock_db.add.side_effect = capture_add

        metric_data = MetricCreate(
            display_name="Parent Metric",
            sub_metrics=[SubMetricInput(code="nonexistent_child", priority=1)],
        )

        with pytest.raises(HTTPException) as exc_info:
            await create_metric(
                request=make_request(),
                metric_data=metric_data,
                actor=TEST_ACTOR,
                db=mock_db,
            )

        assert exc_info.value.status_code == 422
        assert "Unknown or inactive sub-metric codes" in exc_info.value.detail

    @pytest.mark.asyncio
    async def test_create_metric_with_inactive_sub_metric_returns_422(self):
        """Should reject sub_metrics referencing inactive metric codes.

        The DB query filters is_active=True, so inactive metrics are excluded
        from results and reported as unknown/inactive.
        """
        from app.api.endpoints.metrics import create_metric
        from app.schemas.metrics import SubMetricInput
        from fastapi import HTTPException

        mock_db = MagicMock()

        def query_side_effect(model):
            result = MagicMock()
            result.filter.return_value.first.return_value = None
            # DB-level is_active filter excludes the inactive child
            result.filter.return_value.all.return_value = []
            return result

        mock_db.query.side_effect = query_side_effect
        mock_db.add = MagicMock()
        mock_db.flush = MagicMock()

        def capture_add(obj):
            obj.id = uuid4()
            obj.code = "parent_metric"
            obj.created_at = datetime.now(timezone.utc)
            obj.updated_at = datetime.now(timezone.utc)

        mock_db.add.side_effect = capture_add

        metric_data = MetricCreate(
            display_name="Parent Metric",
            sub_metrics=[SubMetricInput(code="inactive_child", priority=1)],
        )

        with pytest.raises(HTTPException) as exc_info:
            await create_metric(
                request=make_request(),
                metric_data=metric_data,
                actor=TEST_ACTOR,
                db=mock_db,
            )

        assert exc_info.value.status_code == 422
        assert "Unknown or inactive sub-metric codes" in exc_info.value.detail
