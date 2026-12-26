"""Confirmation comparisons and observed response limits."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, FiniteFloat

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, DecimalRead
from app.schemas.study_effects_candidates import Bounds, EffectsPredictionSupport, RunsPerUnit

ConfirmationReason = Literal[
    "level_not_designed",
    "factor_units_differ",
    "undeclared_replicates",
    "replicate_group_inconsistent",
    "prediction_out_of_bounds",
    "censored_result",
    "non_positive_response",
    "no_current_values",
    "execution_block_not_fitted",
]


@choice_bearing()
class EffectsConfirmationLimit(ClosedStrict):
    """An inclusive plan limit and its result for an observed run."""

    lower: Annotated[FiniteFloat | None, NotAChoice("Echoes the declared lower limit.")]
    upper: Annotated[FiniteFloat | None, NotAChoice("Echoes the declared upper limit.")]
    verdict: Annotated[
        Literal["pass", "fail", "unknown"], NotAChoice("Reports observed compliance.")
    ]


@choice_bearing()
class EffectsConfirmationRun(ClosedStrict):
    """One confirmation run and its current response evidence."""

    run_id: Annotated[UUID, NotAChoice("Identifies a validation run.")]
    run_name: Annotated[str, NotAChoice("Names a validation run.")]
    value: Annotated[FiniteFloat | None, NotAChoice("Reports the resolved current response.")]
    limits: list[EffectsConfirmationLimit]


@choice_bearing()
class EffectsConfirmationPrediction(ClosedStrict):
    """The predicted response and two-sided interval for the comparison."""

    estimate: FiniteFloat
    support: EffectsPredictionSupport
    interval: Bounds | None


@choice_bearing()
class EffectsConfirmation(ClosedStrict):
    """Confirmation observations and their comparison at one setting."""

    natural: Annotated[dict[str, str | DecimalRead], NotAChoice("Reports the planned setting.")]
    coded: Annotated[dict[str, str | FiniteFloat], NotAChoice("Reports the coded setting.")]
    block: Annotated[str | None, NotAChoice("Names the shared confirmation block, if any.")]
    prediction: EffectsConfirmationPrediction | None
    m: Annotated[int, NotAChoice("Counts runs with resolved values.")]
    units: Annotated[int | None, NotAChoice("Counts independent units with resolved values.")]
    observed_runs_per_unit: Annotated[
        RunsPerUnit | None, NotAChoice("Minimum and maximum runs contributing to an observed unit.")
    ] = Field(default=None, exclude_if=lambda value: value is None)
    grouped_units: Annotated[bool, NotAChoice("Flags units representing several runs.")]
    mean: Annotated[FiniteFloat | None, NotAChoice("Reports the mean on the response scale.")]
    inside: Annotated[bool | None, NotAChoice("Reports whether the mean lies inside the interval.")]
    runs: list[EffectsConfirmationRun]
    reason: Annotated[
        ConfirmationReason | None, NotAChoice("Explains an unavailable prediction or comparison.")
    ]
