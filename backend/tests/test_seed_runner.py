"""Tests for seed runner functionality."""

from unittest.mock import MagicMock, patch

from app.db.seeds.runner import seed_metrics
from app.models.domain import MeasurementType


class TestSeedMetrics:
    """Tests for seed_metrics function."""

    def _create_mock_metric(self, code: str, name: str):
        """Create a mock MeasurementType."""
        metric = MagicMock()
        metric.code = code
        metric.name = name
        return metric

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_creates_new(self, mock_echo, mock_get_metrics):
        mock_get_metrics.return_value = [
            {
                "code": "new_metric",
                "name": "New Metric",
                "is_timeseries": True,
            }
        ]

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query

        seed_metrics(mock_db, dry_run=False)

        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("[CREATE]" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_updates_existing(self, mock_echo, mock_get_metrics):
        mock_get_metrics.return_value = [
            {
                "code": "existing_metric",
                "name": "Updated Name",
                "description": "Updated description",
                "is_timeseries": True,
            }
        ]

        mock_db = MagicMock()
        existing_metric = self._create_mock_metric("existing_metric", "Old Name")

        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = existing_metric
        mock_db.query.return_value = mock_query

        seed_metrics(mock_db, dry_run=False)

        assert existing_metric.name == "Updated Name"
        assert existing_metric.description == "Updated description"
        mock_db.commit.assert_called_once()

        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("[UPDATE]" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_dry_run_no_changes(self, mock_echo, mock_get_metrics):
        mock_get_metrics.return_value = [
            {
                "code": "new_metric",
                "name": "New Metric",
                "is_timeseries": True,
            }
        ]

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None
        mock_db.query.return_value = mock_query

        seed_metrics(mock_db, dry_run=True)

        mock_db.add.assert_not_called()
        mock_db.commit.assert_not_called()

        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("dry-run" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_summary_output(self, mock_echo, mock_get_metrics):
        mock_get_metrics.return_value = [
            {"code": "metric_1", "name": "Metric 1", "is_timeseries": True},
            {"code": "metric_2", "name": "Metric 2", "is_timeseries": True},
        ]

        mock_db = MagicMock()
        existing_metric = self._create_mock_metric("metric_1", "Old Name")

        def filter_side_effect(code_filter):
            mock_result = MagicMock()
            if "metric_1" in str(code_filter):
                mock_result.first.return_value = existing_metric
            else:
                mock_result.first.return_value = None
            return mock_result

        mock_query = MagicMock()
        mock_query.filter.side_effect = filter_side_effect
        mock_db.query.return_value = mock_query

        seed_metrics(mock_db, dry_run=False)

        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("Summary" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_fills_only_empty_quality_rules(self, mock_echo, mock_get_metrics):
        default_rules = [{"rule": "impossible", "params": {"hard_min": 0}, "severity": "warn"}]
        configured_rules = [{"rule": "range", "params": {}, "severity": "error"}]
        mock_get_metrics.return_value = [
            {"code": "empty_rules", "name": "Empty", "quality_rules": default_rules},
            {"code": "configured_rules", "name": "Configured", "quality_rules": default_rules},
        ]
        empty = self._create_mock_metric("empty_rules", "Empty")
        empty.quality_rules = []
        configured = self._create_mock_metric("configured_rules", "Configured")
        configured.quality_rules = configured_rules

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.side_effect = [empty, configured]

        seed_metrics(mock_db, dry_run=False)

        assert empty.quality_rules == [
            {"rule": "impossible", "params": {"hard_min": 0}, "severity": "warn"}
        ]
        assert configured.quality_rules == [{"rule": "range", "params": {}, "severity": "error"}]

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_keeps_configured_range_and_fills_unset_bound(
        self, mock_echo, mock_get_metrics
    ):
        mock_get_metrics.return_value = [
            {
                "code": "temperature",
                "name": "Temperature",
                "valid_range_min": 10.0,
                "valid_range_max": 40.0,
            }
        ]
        existing = MeasurementType(
            code="temperature", name="Old", valid_range_min=None, valid_range_max=55.0
        )

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = existing

        seed_metrics(mock_db, dry_run=False)

        assert existing.name == "Temperature"
        assert existing.valid_range_min == 10.0
        assert existing.valid_range_max == 55.0
