"""Aggregate native run summaries and nearest-observation cells by treatment."""

from app.schemas.experiment_design import TreatmentRead
from app.schemas.run_comparison_treatments import (
    TreatmentStatistics,
    TreatmentSummary,
    TreatmentTimeExclusion,
    TreatmentTimeResult,
)
from app.schemas.runs import RunComparisonTimeRequest
from app.schemas.series import SeriesSummary
from app.services.comparison_at_time import TimeCell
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


def treatment_time_results(
    treatments: list[TreatmentRead], columns: list[RunComparisonTimeRequest], cells: list[TimeCell]
) -> list[TreatmentTimeResult]:
    """Pool the existing nearest-observation cells on a common scientific basis."""
    by_run = {
        (cell.result.metric_code, cell.result.requested_hours, cell.result.run_id): cell
        for cell in cells
    }
    results = []
    for column in columns:
        for treatment in treatments:
            members = [
                by_run[column.metric_code, column.requested_hours, str(run_id)]
                for run_id in treatment.run_ids
            ]
            compatible = len({cell.identity for cell in members if cell.identity is not None}) <= 1
            values, excluded = [], []
            unit = None
            for cell, _ in members:
                if cell.reason is not None:
                    excluded.append(TreatmentTimeExclusion(run_id=cell.run_id, reason=cell.reason))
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
