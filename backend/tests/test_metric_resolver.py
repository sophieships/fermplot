"""Tests for MetricResolver service."""

from unittest.mock import MagicMock

import pytest

from app.services.metric_resolver import MetricResolver


class TestResolveWithMockedDB:
    """Tests using mocked database session."""

    def _create_mock_metric(self, code: str, name: str, alt_names: list[str] | None = None):
        """Create a mock MeasurementType."""
        metric = MagicMock()
        metric.code = code
        metric.name = name
        metric.alternative_names = alt_names or []
        metric.method = None
        metric.basis = None
        metric.wavelength = None
        metric.assay_type = None
        metric.is_active = True
        return metric

    @pytest.mark.parametrize(
        ("column_name", "expected_code"),
        [
            ("Temperature (°C)", "temperature"),
            ("DO (%)", "dissolved_oxygen"),
            ("Glucose (g/L)", "glucose"),
            ("Temperature", "temperature"),
            ("pH", "ph_online"),
            ("  Temperature  ", "temperature"),
            ("OD 600", "od_600"),
            ("OD (600nm)", "optical_density"),
        ],
    )
    def test_column_headers_match_once_their_unit_suffix_and_spacing_are_dropped(
        self, column_name, expected_code
    ):
        mock_db = MagicMock()
        catalog = [
            self._create_mock_metric("temperature", "Temperature"),
            self._create_mock_metric("dissolved_oxygen", "DO"),
            self._create_mock_metric("glucose", "Glucose"),
            self._create_mock_metric("ph_online", "pH"),
            self._create_mock_metric("od_600", "OD 600"),
            self._create_mock_metric("optical_density", "OD"),
        ]

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = catalog
        mock_db.query.return_value = mock_query

        result = MetricResolver(mock_db).resolve(column_name)

        assert result.metric.code == expected_code
        assert result.confidence == 100.0

    def test_exact_match_by_code(self):
        mock_db = MagicMock()
        mock_metric = self._create_mock_metric("ph_online", "Online pH")

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        result = resolver.resolve("ph_online")

        assert result.metric == mock_metric
        assert result.confidence == 100.0

    def test_exact_match_by_name(self):
        mock_db = MagicMock()
        mock_metric = self._create_mock_metric("ph_online", "Online pH")

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        result = resolver.resolve("Online pH")

        assert result.metric == mock_metric
        assert result.confidence == 100.0

    def test_exact_match_by_alternative_name(self):
        mock_db = MagicMock()
        mock_metric = self._create_mock_metric("ph_online", "Online pH", ["pH", "ph", "Acidity"])

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        result = resolver.resolve("pH")

        assert result.metric == mock_metric
        assert result.confidence == 100.0

    def test_no_match_returns_empty_candidates(self):
        mock_db = MagicMock()
        mock_metric = self._create_mock_metric("ph_online", "Online pH")

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        result = resolver.resolve("completely_unknown_metric")

        assert result.metric is None
        assert result.confidence == 0.0
        assert result.candidates == []

    def test_ambiguous_returns_multiple_candidates(self):
        mock_db = MagicMock()
        mock_metric1 = self._create_mock_metric("temperature_c", "Temperature Celsius")
        mock_metric2 = self._create_mock_metric("temperature_f", "Temperature Fahrenheit")

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric1, mock_metric2]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        result = resolver.resolve("temperature")

        assert len(result.candidates) >= 1

    def test_exact_name_collision_returns_ambiguous_candidates(self):
        mock_db = MagicMock()
        metric_hplc = self._create_mock_metric("glucose_method_hplc", "Glucose")
        metric_hplc.method = "HPLC"
        metric_enzymatic = self._create_mock_metric("glucose_method_enzymatic", "Glucose")
        metric_enzymatic.method = "enzymatic"

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [metric_hplc, metric_enzymatic]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        result = resolver.resolve("Glucose")

        assert result.metric is None
        assert result.confidence == 100.0
        assert [candidate.code for candidate, _ in result.candidates] == [
            "glucose_method_enzymatic",
            "glucose_method_hplc",
        ]

    def test_resolve_batch_processes_all_columns(self):
        mock_db = MagicMock()
        mock_metric = self._create_mock_metric("ph_online", "Online pH", ["pH"])

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        results = resolver.resolve_batch(["pH", "unknown", "Online pH"])

        assert "pH" in results
        assert "unknown" in results
        assert "Online pH" in results
        assert results["pH"].metric == mock_metric
        assert results["Online pH"].metric == mock_metric
        assert results["unknown"].metric is None
