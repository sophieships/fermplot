"""Headline productivity response declarations for generated studies."""

from typing import Literal

from app.db.corpus.studies import (
    StudyBalanceInput,
    StudyProductivityInputs,
    StudyProductivityResponse,
)

PRODUCTIVITY_LABEL = "Volumetric productivity (final pre-harvest volume)"


def productivity_response(
    position: int,
    metric_code: str = "product_concentration",
    *,
    source_kind: Literal["measurements", "assay_results"] = "measurements",
) -> StudyProductivityResponse:
    """Declare a headline productivity readout on a broth product assay."""
    return StudyProductivityResponse(
        label=PRODUCTIVITY_LABEL,
        position=position,
        method="volumetric_productivity:v1",
        unit="g/(L·h)",
        max_bracket_gap_hours=0.5,
        inputs=StudyProductivityInputs(
            concentration=StudyBalanceInput(metric_code=metric_code, source_kind=source_kind),
            sampled_volume=StudyBalanceInput(
                metric_code="sampled_volume", source_kind="measurements"
            ),
        ),
    )
