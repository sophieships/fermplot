"""The runs list summary refuses malformed column specs and non-finite sparkline points."""

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.schemas.run_summaries import MAX_SUMMARY_COLUMNS, RunSummarySparkline
from app.services.run_summaries import parse_summary_columns


class TestSummaryColumnParsing:
    """The column spec is a wire format, so a malformed one is a 422, never a guess."""

    def test_parses_metric_columns(self):
        assert parse_summary_columns(["metric:titer:last", "metric:vcd:max"]) == [
            ("titer", "last"),
            ("vcd", "max"),
        ]

    def test_drops_a_repeated_column(self):
        assert parse_summary_columns(["metric:titer:last", "metric:titer:last"]) == [
            ("titer", "last")
        ]

    @pytest.mark.parametrize(
        "spec",
        ["titer:last", "metric:titer", "metric::last", "metric:titer:median"],
    )
    def test_rejects_a_malformed_spec(self, spec: str):
        with pytest.raises(HTTPException) as error:
            parse_summary_columns([spec])
        assert error.value.status_code == 422

    def test_rejects_more_columns_than_a_page_can_show(self):
        specs = [f"metric:metric_{index}:last" for index in range(MAX_SUMMARY_COLUMNS + 1)]
        with pytest.raises(HTTPException) as error:
            parse_summary_columns(specs)
        assert error.value.status_code == 422


@pytest.mark.parametrize("bad", [float("inf"), float("nan")])
def test_run_summary_sparkline_rejects_non_finite_points(bad):
    with pytest.raises(ValidationError, match="finite"):
        RunSummarySparkline(times=[0.0, 1.0], values=[0.1, bad], original_point_count=2)
