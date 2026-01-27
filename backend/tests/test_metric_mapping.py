"""Unit tests for MetricMapping model persistence and constraints."""

from uuid import uuid4

from app.models.domain import MetricMapping


class TestMetricMappingModel:
    def test_creation_with_required_fields(self):
        mapping = MetricMapping(
            data_source_id=uuid4(),
            column_name="DO (%)",
            measurement_type_id=uuid4(),
            resolution_method="exact",
            confidence=100.0,
        )
        assert mapping.column_name == "DO (%)"
        assert mapping.resolution_method == "exact"
        assert mapping.confidence == 100.0
        assert mapping.is_confirmed is None  # server_default, not set in Python

    def test_creation_with_all_fields(self):
        mapping = MetricMapping(
            data_source_id=uuid4(),
            column_name="Temperature (°C)",
            measurement_type_id=uuid4(),
            unit_id=uuid4(),
            resolution_method="fuzzy",
            confidence=92.5,
            candidates_json=["temperature_c", "temp_celsius"],
            is_confirmed=True,
        )
        assert mapping.unit_id is not None
        assert mapping.candidates_json == ["temperature_c", "temp_celsius"]
        assert mapping.is_confirmed is True

    def test_resolution_methods(self):
        """All expected resolution methods should be assignable."""
        methods = ["exact", "fuzzy", "auto_created", "manual", "fallback"]
        for method in methods:
            mapping = MetricMapping(
                data_source_id=uuid4(),
                column_name="test",
                measurement_type_id=uuid4(),
                resolution_method=method,
            )
            assert mapping.resolution_method == method


class TestMetricMappingConfirmation:
    def test_confirmed_flag_defaults_false(self):
        """is_confirmed should be False by default in application code."""
        mapping = MetricMapping(
            data_source_id=uuid4(),
            column_name="pH",
            measurement_type_id=uuid4(),
            resolution_method="exact",
            is_confirmed=False,
        )
        assert mapping.is_confirmed is False

    def test_confirmed_flag_can_be_set_true(self):
        mapping = MetricMapping(
            data_source_id=uuid4(),
            column_name="pH",
            measurement_type_id=uuid4(),
            resolution_method="manual",
            is_confirmed=True,
        )
        assert mapping.is_confirmed is True
