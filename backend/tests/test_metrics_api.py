"""Tests for metrics API endpoints."""

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import ValidationError
from starlette.routing import Match

from app.kernel.refusals import Refusal
from app.main import app
from app.schemas.metrics import MetricCreate, MetricUpdate, QualityRuleConfigList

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
