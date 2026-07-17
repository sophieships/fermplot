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
        """Should create new metrics when they don't exist."""
        mock_get_metrics.return_value = [
            {
                "code": "new_metric",
                "name": "New Metric",
                "is_timeseries": True,
            }
        ]

        mock_db = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = None  # Not existing
        mock_db.query.return_value = mock_query

        seed_metrics(mock_db, dry_run=False)

        # Should have added a new metric
        mock_db.add.assert_called_once()
        mock_db.commit.assert_called_once()

        # Check echo output
        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("[CREATE]" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_updates_existing(self, mock_echo, mock_get_metrics):
        """Should update existing metrics."""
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

        # Should have updated the existing metric
        assert existing_metric.name == "Updated Name"
        assert existing_metric.description == "Updated description"
        mock_db.commit.assert_called_once()

        # Check echo output
        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("[UPDATE]" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_dry_run_no_changes(self, mock_echo, mock_get_metrics):
        """Should not make changes in dry-run mode."""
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

        # Should NOT have added or committed
        mock_db.add.assert_not_called()
        mock_db.commit.assert_not_called()

        # Check echo output shows dry-run message
        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("dry-run" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_idempotent(self, mock_echo, mock_get_metrics):
        """Running seed twice should produce same result (idempotent)."""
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
        existing_metric.name = "Test Metric"  # Same values
        existing_metric.description = "Test description"

        mock_query = MagicMock()
        mock_query.filter.return_value.first.return_value = existing_metric
        mock_db.query.return_value = mock_query

        # Run seed twice
        seed_metrics(mock_db, dry_run=False)
        seed_metrics(mock_db, dry_run=False)

        # Both runs should succeed without errors
        # The metric values are set each time (idempotent update)
        assert mock_db.commit.call_count == 2

    @patch("app.db.seeds.runner.get_metrics")
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_summary_output(self, mock_echo, mock_get_metrics):
        """Should output summary with counts."""
        mock_get_metrics.return_value = [
            {"code": "metric_1", "name": "Metric 1", "is_timeseries": True},
            {"code": "metric_2", "name": "Metric 2", "is_timeseries": True},
        ]

        mock_db = MagicMock()
        existing_metric = self._create_mock_metric("metric_1", "Old Name")

        def filter_side_effect(code_filter):
            mock_result = MagicMock()
            # First call returns existing, second returns None
            if "metric_1" in str(code_filter):
                mock_result.first.return_value = existing_metric
            else:
                mock_result.first.return_value = None
            return mock_result

        mock_query = MagicMock()
        mock_query.filter.side_effect = filter_side_effect
        mock_db.query.return_value = mock_query

        seed_metrics(mock_db, dry_run=False)

        # Check summary output contains counts
        echo_calls = [str(c) for c in mock_echo.call_args_list]
        assert any("Summary" in c for c in echo_calls)

    @patch("app.db.seeds.runner.get_metrics", return_value=[])
    @patch("app.db.seeds.runner.click.echo")
    def test_seed_metrics_deactivates_legacy_collisions(
        self,
        mock_echo,
        mock_get_metrics,
    ):
        legacy = self._create_mock_metric("ph_online", "Online pH")
        legacy.is_active = True
        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.all.return_value = [legacy]

        seed_metrics(mock_db)

        assert legacy.is_active is False
        mock_db.commit.assert_called_once()
