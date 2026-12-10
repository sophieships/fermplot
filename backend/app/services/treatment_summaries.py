"""Aggregate native run summaries and nearest-observation cells by treatment."""

from app.schemas.experiment_design import TreatmentRead
from app.schemas.run_comparison_treatments import (
    TreatmentStatistics,
    TreatmentSummary,
    TreatmentTimeExclusion,
    TreatmentTimeResult,
)
from app.schemas.runs import RunComparisonTimeResult
from app.schemas.series import SeriesSummary
from app.services.comparison_at_time import ComparisonAtTimes
from app.services.treatment_statistics import treatment_values


def treatment_summary(
    panel_id: str, treatment_id: str, summaries: list[SeriesSummary]
) -> TreatmentSummary:
    """Summarize each statistic across the runs that reported it."""
    return TreatmentSummary(
        panel_id=panel_id,
        treatment_id=treatment_id,
        last=TreatmentStatistics(
            **treatment_values([summary.last for summary in summaries if summary.last is not None])
        ),
        min=TreatmentStatistics(**treatment_values([summary.min for summary in summaries])),
        max=TreatmentStatistics(**treatment_values([summary.max for summary in summaries])),
        mean=TreatmentStatistics(**treatment_values([summary.mean for summary in summaries])),
    )


def _exclusion(cell: RunComparisonTimeResult) -> TreatmentTimeExclusion:
    if cell.series_count > 1:
        reason = "multiple_series"
    elif cell.tie_count > 1:
        reason = "tie"
    elif cell.distance_hours is not None:
        reason = "out_of_tolerance"
    else:
        reason = "no_value"
    return TreatmentTimeExclusion(run_id=cell.run_id, reason=reason)


def treatment_time_results(
    treatments: list[TreatmentRead], at_times: ComparisonAtTimes, run_ids: list[str]
) -> list[TreatmentTimeResult]:
    """Pool the existing nearest-observation cells on a common scientific basis."""
    by_run = {
        (cell.metric_code, cell.requested_hours, cell.run_id): cell
        for cell in at_times.results(run_ids)
    }
    results = []
    for column in at_times.columns:
        for treatment in treatments:
            cells = [
                by_run[column.metric_code, column.requested_hours, str(run_id)]
                for run_id in treatment.run_ids
            ]
            compatible = (
                len({at_times.identity(cell) for cell in cells if cell.value is not None}) <= 1
            )
            values, excluded = [], []
            unit = None
            for cell in cells:
                if cell.value is None:
                    excluded.append(_exclusion(cell))
                elif compatible:
                    values.append(cell.value)
                    unit = cell.unit
                else:
                    excluded.append(
                        TreatmentTimeExclusion(run_id=cell.run_id, reason="incompatible_series")
                    )
            results.append(
                TreatmentTimeResult(
                    treatment_id=treatment.id,
                    metric_code=column.metric_code,
                    requested_hours=column.requested_hours,
                    unit=unit,
                    excluded_runs=excluded,
                    **treatment_values(values),
                )
            )
    return results
