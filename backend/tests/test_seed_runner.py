"""Tests for seed runner functionality."""

from unittest.mock import MagicMock, patch

from app.db.seeds.runner import seed_metrics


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
    def test_seed_metrics_idempotent(self, mock_echo, mock_get_metrics):
        metric_data = {
            "code": "test_metric",
            "name": "Test Metric",
            "description": "Test description",
            "is_timeseries": True,
        }
        mock_get_metrics.return_value = [metric_data]

        mock_db = MagicMock()
        existing_metric = MagicMock()
        existing_metric.code = "test_metric"
        existing_metric.name = "Test Metric"
        existing_metric.description = "Test description"

        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = existing_metric
        mock_db.query.return_value = mock_query

        seed_metrics(mock_db, dry_run=False)
        seed_metrics(mock_db, dry_run=False)

        assert mock_db.commit.call_count == 2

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
