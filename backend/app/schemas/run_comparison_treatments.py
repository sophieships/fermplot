"""Treatment line columns and their shared panel coordinates."""

from typing import Literal, TypedDict
from uuid import UUID

from pydantic import ConfigDict, FiniteFloat

from app.kernel.refusals import Refusal, RefusalKind
from app.schemas.common import ResponseModel
from app.schemas.experiment_design import TreatmentRead

MAX_TREATMENT_RUNS = 48
MAX_TREATMENTS = 12


def treatment_cap_refusal() -> Refusal:
    """Report both bounds when either treatment cap is exceeded."""
    return Refusal(
        RefusalKind.INVALID,
        "comparison_treatment_cap",
        message=(
            f"Treatment comparisons accept up to {MAX_TREATMENT_RUNS} runs "
            f"and {MAX_TREATMENTS} treatments."
        ),
        max_runs=MAX_TREATMENT_RUNS,
        max_treatments=MAX_TREATMENTS,
    )


class TreatmentPanel(ResponseModel):
    """Scientific identity shared by the native series in one panel."""

    model_config = ConfigDict(frozen=True)

    metric_code: str
    metric_id: UUID
    metric_version: int | None
    unit_id: UUID | None
    unit_symbol: str | None
    method: str | None
    basis: str | None
    source_kind: Literal["timeseries", "assay"]
    frame: Literal["run_relative", "anchor_relative"]


class TreatmentGrid(ResponseModel):
    """One time grid in hours shared by the treatment lines of a panel."""

    panel_id: str
    panel: TreatmentPanel
    times: list[FiniteFloat]


type TreatmentExclusionReason = Literal["multiple_series", "no_anchor", "no_readings"]


class TreatmentExclusion(ResponseModel):
    """One treatment member that cannot contribute to a panel."""

    run_id: UUID
    reason: TreatmentExclusionReason


class TreatmentSeries(ResponseModel):
    """Parallel statistical columns indexed by the panel's grid."""

    panel_id: str
    treatment_id: str
    run_ids: list[UUID]
    excluded_runs: list[TreatmentExclusion]
    n: list[int]
    mean: list[FiniteFloat | None]
    sd: list[FiniteFloat | None]
    min: list[FiniteFloat | None]
    max: list[FiniteFloat | None]


class TreatmentStatistics(ResponseModel):
    """Distribution of the available member values for a scalar cell."""

    n: int
    mean: FiniteFloat | None
    sd: FiniteFloat | None
    min: FiniteFloat | None
    max: FiniteFloat | None


class TreatmentSummary(ResponseModel):
    """Statistics across the native run summaries of a treatment and panel."""

    panel_id: str
    treatment_id: str
    last: TreatmentStatistics
    min: TreatmentStatistics
    max: TreatmentStatistics
    mean: TreatmentStatistics


type ComparisonTimeReason = Literal[
    "missing_anchor",
    "missing_absolute_timestamps",
    "missing_relative_time",
    "multiple_series",
    "no_value",
    "out_of_tolerance",
    "tie",
]


class TreatmentTimeExclusion(ResponseModel):
    """One member whose nearest observation cannot contribute to a treatment cell."""

    run_id: str
    reason: ComparisonTimeReason | Literal["incompatible_series"]


class TreatmentTimeResult(TreatmentStatistics):
    """Statistics across a treatment's per-run nearest observations at a requested hour."""

    treatment_id: str
    metric_code: str
    requested_hours: FiniteFloat
    unit: str | None
    excluded_runs: list[TreatmentTimeExclusion]


class TreatmentLines(TypedDict):
    """Panel results computed only for treatment comparisons."""

    treatments: list[TreatmentRead]
    treatment_grids: list[TreatmentGrid]
    treatment_series: list[TreatmentSeries]
    treatment_summaries: list[TreatmentSummary]
    t_quantiles: dict[int, float]
