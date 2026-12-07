"""Tests for metrics API endpoints."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import ValidationError
from starlette.routing import Match

from app.kernel.refusals import Refusal
from app.main import app
from app.models.domain import MeasurementType
from app.schemas.metrics import MetricCreate, MetricUpdate, QualityRuleConfigList
from tests.db_doubles import FakeQuery
from tests.identity_doubles import matches_criterion

BOUNDED = {"display_name": "Bounded metric"}


def test_discovery_selected_metric_namespace_preserves_the_selected_metric_code():
    def route_for(path):
        scope = {"type": "http", "path": path, "method": "GET", "root_path": ""}
        return next(
            route
            for route in iter_route_contexts(app.routes)
            if isinstance(route.original_route, APIRoute) and route.matches(scope)[0] == Match.FULL
        )

    assert route_for("/api/metric-types/selected").operation_id == "get_selected_metric_types"
    assert route_for("/api/metrics/selected").path == "/api/metrics/{code}"


@pytest.mark.parametrize("method,path", [("POST", "/api/metrics"), ("PUT", "/api/metrics/glucose")])
@pytest.mark.parametrize(
    "body,loc",
    [
        *(
            ({**BOUNDED, field: value}, ["body", field])
            for field in ("validation_min", "validation_max")
            for value in (-1e10, -1e9, -999999999.9999999, 999999999.9999999, 1e9, 1e10)
        ),
        ({"display_name": "m" * 101}, ["body", "display_name"]),
        ({**BOUNDED, "sub_metrics": [{"code": "m" * 51}]}, ["body", "sub_metrics", 0, "code"]),
        (
            {**BOUNDED, "sub_metrics": [{"code": "glucose", "priority": 2147483648}]},
            ["body", "sub_metrics", 0, "priority"],
        ),
    ],
)
def test_metric_column_overflow_returns_422(method, path, body, loc, api_client, principal_factory):
    client = api_client(principal=principal_factory(platform_roles=["admin"]), lifespan=False)
    response = client.request(method, path, json=body)

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == loc


class TestMetricSchemas:
    """Unit tests for Pydantic schema validators."""

    @pytest.mark.parametrize(
        ("validation_min", "validation_max"),
        [(0.0, 100.0), (50.0, 50.0), (0.0, None), (None, 100.0)],
        ids=["min_below_max", "min_equals_max", "min_only", "max_only"],
    )
    def test_validation_range_accepted(self, validation_min, validation_max):
        metric = MetricCreate(
            display_name="Test Metric",
            validation_min=validation_min,
            validation_max=validation_max,
        )
        assert metric.validation_min == validation_min
        assert metric.validation_max == validation_max

    def test_validation_range_min_greater_than_max_rejected(self):
        with pytest.raises(ValueError, match="validation_min must be <= validation_max"):
            MetricCreate(display_name="Test Metric", validation_min=100.0, validation_max=0.0)

    def test_quality_rule_schema_rejects_unknown_rules(self):
        with pytest.raises(ValueError, match="Unknown quality rule"):
            QualityRuleConfigList(
                quality_rules=[
                    {"rule": "mystery", "params": {}, "severity": "warn"},
                ]
            )

    def test_quality_rule_schema_rejects_invalid_params(self):
        with pytest.raises(ValueError, match="impossible rule requires hard_min"):
            QualityRuleConfigList(
                quality_rules=[
                    {"rule": "impossible", "params": {}, "severity": "warn"},
                ]
            )


class TestMetricUpdateSchema:
    """Unit tests for MetricUpdate validators."""

    def test_update_validation_range_rejected(self):
        with pytest.raises(ValueError, match="validation_min must be <= validation_max"):
            MetricUpdate(validation_min=100.0, validation_max=0.0)


class TestGenerateCode:
    """Unit tests for code generation from display_name."""

    @pytest.mark.parametrize(
        ("display_name", "expected_code"),
        [
            ("Online pH", "online_ph"),
            ("Temperature", "temperature"),
            ("Viable Cell Density", "viable_cell_density"),
            ("DO (%)", "do"),
            ("Biomass  (g/L)", "biomass_g_l"),
            ("  Leading and Trailing  ", "leading_and_trailing"),
            ("Turbidité μg/mL", "turbidit_g_ml"),
            ("___Already__Slugged___", "already_slugged"),
        ],
    )
    def test_generate_code_normalizes_edge_cases(self, display_name, expected_code):
        from app.api.endpoints.metrics import _generate_code

        assert _generate_code(display_name) == expected_code

    @pytest.mark.parametrize("display_name", ["", "   ", "-"])
    def test_generate_code_raises_on_empty_slug(self, display_name):
        from app.api.endpoints.metrics import _generate_code

        with pytest.raises(Refusal) as refused:
            _generate_code(display_name)
        assert (refused.value.status, refused.value.detail) == (422, {"code": "metric_code_empty"})


class TestMetricsEndpointsWithMocks:
    """Tests for metrics endpoints using mocked database."""

    @pytest.fixture(autouse=True)
    def _disable_audit_strict(self, monkeypatch, http_request):
        """Mock DB tests don't resolve FastAPI Depends; disable strict audit."""
        monkeypatch.setenv("AUDIT_STRICT", "false")
        self.request = http_request

    def test_list_metrics_refuses_unknown_quantity_kind(self, api_client, principal_factory):
        client = api_client(db=MagicMock(), principal=principal_factory())
        response = client.get(
            "/api/metrics", params={"quantity_kind": ["concentration", "unknown"]}
        )
        assert response.status_code == 422, response.text
        assert response.json()["detail"][0]["loc"] == ["query", "quantity_kind", 1]

    @pytest.mark.parametrize(
        "payload",
        [
            {"display_name": "x" * 51, "method": "HPLC"},
            {"display_name": "X", "method": "x" * 50},
            {"display_name": "X", "basis": "x" * 50},
            {"display_name": "X", "method": "0" * 9, "basis": "0" * 5, "wavelength": 4.04e213},
            {"display_name": "X", "assay_type": "x" * 50},
        ],
    )
    def test_create_refuses_long_code_before_insert(self, payload, api_client, principal_factory):
        db = MagicMock()
        client = api_client(db=db, principal=principal_factory(platform_roles=["admin"]))

        response = client.post("/api/metrics", json=payload)

        assert response.status_code == 422, response.text
        assert response.json() == {"detail": {"code": "metric_code_too_long", "limit": 50}}
        db.add.assert_not_called()
        db.commit.assert_not_called()

    def test_create_refuses_display_name_longer_than_column(self, api_client, principal_factory):
        client = api_client(db=MagicMock(), principal=principal_factory(platform_roles=["admin"]))

        response = client.post("/api/metrics", json={"display_name": "X" + " " * 100})

        assert response.status_code == 422, response.text
        (error,) = response.json()["detail"]
        assert error["loc"] == ["body", "display_name"]
        assert error["type"] == "string_too_long"
        assert error["ctx"] == {"max_length": 100}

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
        metric.reported_as = kwargs.get("reported_as")
        metric.method = kwargs.get("method")
        metric.basis = kwargs.get("basis")
        metric.wavelength = kwargs.get("wavelength")
        metric.assay_type = kwargs.get("assay_type")
        metric.is_timeseries = kwargs.get("is_timeseries", True)
        metric.alternative_names = kwargs.get("alternative_names", [])
        metric.valid_range_min = kwargs.get("valid_range_min")
        metric.valid_range_max = kwargs.get("valid_range_max")
        metric.analysis_role = kwargs.get("analysis_role")
        metric.quantity_kind = kwargs.get("quantity_kind")
        metric.species = kwargs.get("species")
        metric.current_version = kwargs.get("current_version", 1)
        metric.is_active = kwargs.get("is_active", True)
        metric.is_reviewed = kwargs.get("is_reviewed", True)
        metric.created_at = kwargs.get("created_at", datetime.now(timezone.utc))
        metric.updated_at = kwargs.get("updated_at", datetime.now(timezone.utc))
        return metric

    @pytest.mark.parametrize(
        "options,expected_codes",
        [
            ({}, ["reviewed", "unreviewed"]),
            ({"include_unreviewed": False}, ["reviewed"]),
            ({"include_inactive": True}, ["reviewed", "unreviewed", "inactive"]),
        ],
    )
    def test_list_metrics_filters_and_pages(
        self, options, expected_codes, api_client, principal_factory, monkeypatch
    ):
        query = FakeQuery(
            [
                self._create_mock_metric(code="reviewed"),
                self._create_mock_metric(code="unreviewed", is_reviewed=False),
                self._create_mock_metric(code="inactive", is_active=False),
            ]
        )

        def filter_rows(*criteria):
            query.items = [
                row for row in query.items if all(matches_criterion(row, c) for c in criteria)
            ]
            return query

        monkeypatch.setattr(query, "filter", filter_rows)
        db = MagicMock()
        db.query.return_value = query
        client = api_client(db=db, principal=principal_factory())
        offset = 1 if len(expected_codes) > 1 else 0
        response = client.get("/api/metrics", params={**options, "limit": 1, "offset": offset})

        assert response.status_code == 200, response.text
        assert response.json()["total"] == len(expected_codes)
        assert [item["code"] for item in response.json()["metrics"]] == expected_codes[
            offset : offset + 1
        ]

    def test_metric_responses_serialize_display_name(self, api_client, principal_factory):

        metric = self._create_mock_metric(
            code="glucose_conc",
            name="Glucose Concentration",
            valid_range_min=0.0,
            valid_range_max=100.0,
            method="HPLC",
            basis="dry_weight",
            wavelength=600.0,
            assay_type="offline",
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

        client = api_client(
            db=mock_db,
            principal=principal_factory(display_name="Test User", principal_type="user", roles=[]),
        )
        with patch("app.api.endpoints.metric_reads.fetch_sub_metrics", return_value=[]):
            list_response = client.get(
                "/api/metrics",
                params={"include_inactive": True, "include_unreviewed": True},
            )
            detail_response = client.get("/api/metrics/glucose_conc")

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
        assert {
            key: detail_body[key] for key in ("method", "basis", "wavelength", "assay_type")
        } == {
            "method": "HPLC",
            "basis": "dry_weight",
            "wavelength": 600.0,
            "assay_type": "offline",
        }
        assert "name" not in detail_body
        assert "valid_range_min" not in detail_body
        assert "current_version" not in detail_body

    def test_get_metric_not_found_returns_404(self):
        from app.api.endpoints.metric_reads import get_metric

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query

        with pytest.raises(Refusal) as exc_info:
            get_metric(
                request=self.request(),
                code="nonexistent",
                db=mock_db,
            )

        assert (exc_info.value.status, exc_info.value.detail) == (404, {"code": "metric_not_found"})

    @pytest.mark.parametrize(
        "params,message",
        [
            ({"window": 0}, "spike.window must be a positive integer"),
            ({"window": 5, "windwo": 5}, "spike rule does not accept params: windwo"),
        ],
    )
    def test_quality_rule_endpoint_rejects_invalid_params(
        self, params, message, api_client, principal_factory
    ):
        client = api_client(principal=principal_factory(platform_roles=["admin"]), db=MagicMock())
        response = client.put(
            f"/api/metric-types/{uuid4()}/quality-rules",
            json={"quality_rules": [{"rule": "spike", "params": params, "severity": "warn"}]},
        )
        assert response.status_code == 422
        assert message in response.text

    def test_resolve_metrics_separates_known_and_unknown_columns(self):
        from app.api.endpoints.metric_reads import resolve_metrics
        from app.schemas.metrics import MetricResolveRequest
        from app.services.metric_resolver import ResolveResult

        metric = self._create_mock_metric("ph_online", "Online pH")
        with patch("app.api.endpoints.metric_reads.MetricResolver") as resolver:
            resolver.return_value.resolve.side_effect = [
                ResolveResult(metric=metric, confidence=100.0, candidates=[(metric, 100.0)]),
                ResolveResult(metric=None, confidence=0.0, candidates=[]),
            ]
            result = resolve_metrics(
                request=self.request(),
                resolve_request=MetricResolveRequest(column_names=["pH", "unknown_column"]),
                db=MagicMock(),
            )
        assert list(result.resolved) == ["pH"]
        assert result.resolved["pH"].code == "ph_online"
        assert result.unresolved == ["unknown_column"]


class TestSubMetricSchemas:
    """Unit tests for sub-metric schema validators."""

    def test_sub_metric_input_rejects_empty_code(self):
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValidationError) as error:
            SubMetricInput(code="", priority=1)
        assert [(item["loc"], item["type"]) for item in error.value.errors()] == [
            (("code",), "string_too_short"),
        ]

    def test_sub_metric_input_rejects_negative_priority(self):
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValidationError) as error:
            SubMetricInput(code="valid_code", priority=-1)
        assert [(item["loc"], item["type"]) for item in error.value.errors()] == [
            (("priority",), "greater_than_equal"),
        ]

    def test_metric_create_rejects_duplicate_sub_metric_codes(self):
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
        from app.schemas.metrics import SubMetricInput

        with pytest.raises(ValueError, match="unique"):
            MetricUpdate(
                sub_metrics=[
                    SubMetricInput(code="child_a", priority=1),
                    SubMetricInput(code="child_a", priority=2),
                ]
            )
