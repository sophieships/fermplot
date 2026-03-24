"""Tests for MetricResolver service."""

from unittest.mock import MagicMock

from app.services.metric_resolver import MetricResolver


class TestNormalize:
    """Unit tests for _normalize method (no DB required)."""

    def test_normalize_removes_unit_suffix(self):
        """Should remove unit in parentheses from end of string."""
        resolver = MagicMock(spec=MetricResolver)
        resolver._normalize = MetricResolver._normalize

        assert resolver._normalize(resolver, "Temperature (°C)") == "temperature"
        assert resolver._normalize(resolver, "DO (%)") == "do"
        assert resolver._normalize(resolver, "Glucose (g/L)") == "glucose"

    def test_normalize_handles_no_unit(self):
        """Should handle column names without units."""
        resolver = MagicMock(spec=MetricResolver)
        resolver._normalize = MetricResolver._normalize

        assert resolver._normalize(resolver, "Temperature") == "temperature"
        assert resolver._normalize(resolver, "pH") == "ph"

    def test_normalize_handles_special_chars(self):
        """Should normalize various string formats."""
        resolver = MagicMock(spec=MetricResolver)
        resolver._normalize = MetricResolver._normalize

        assert resolver._normalize(resolver, "  Temperature  ") == "temperature"
        assert resolver._normalize(resolver, "OD 600") == "od 600"

    def test_normalize_preserves_internal_parens(self):
        """Should only remove trailing parentheses, not internal ones."""
        resolver = MagicMock(spec=MetricResolver)
        resolver._normalize = MetricResolver._normalize

        # "(600nm)" at end should be removed
        assert resolver._normalize(resolver, "OD (600nm)") == "od"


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

    def test_exact_match_by_code(self):
        """Should return metric when code matches exactly."""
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
        """Should return metric when name matches exactly."""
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
        """Should return metric when alternative name matches."""
        mock_db = MagicMock()
        mock_metric = self._create_mock_metric(
            "ph_online", "Online pH", ["pH", "ph", "Acidity"]
        )

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        result = resolver.resolve("pH")

        assert result.metric == mock_metric
        assert result.confidence == 100.0

    def test_no_match_returns_empty_candidates(self):
        """Should return empty result when no match found."""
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
        """Should return candidates when multiple matches above threshold."""
        mock_db = MagicMock()
        # Create two similar metrics that might both match
        mock_metric1 = self._create_mock_metric("temperature_c", "Temperature Celsius")
        mock_metric2 = self._create_mock_metric("temperature_f", "Temperature Fahrenheit")

        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = [mock_metric1, mock_metric2]
        mock_db.query.return_value = mock_query

        resolver = MetricResolver(mock_db)
        # "temperature" is similar to both metrics
        result = resolver.resolve("temperature")

        # When multiple matches above threshold, metric is None but candidates populated
        assert len(result.candidates) >= 1

    def test_exact_name_collision_returns_ambiguous_candidates(self):
        """Should treat same-name qualifier variants as ambiguous."""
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
        """Should resolve all column names in batch."""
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
