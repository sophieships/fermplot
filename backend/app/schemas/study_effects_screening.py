"""Exploratory screening results and the design's omitted interaction aliases."""

from typing import Annotated, Literal

from pydantic import Field

from app.schemas.analysis_plans import EffectsModel
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, FiniteFloat

_SCREENING_CONTRAST = NotAChoice("Reports a fitted contrast on the named scale.")


class EffectsAlias(ClosedStrict):
    """A correlation between an omitted interaction column and another model column."""

    levels: Annotated[
        list[str | None], NotAChoice("Reports a value or identifier from the fitted model.")
    ] = Field(min_length=2, max_length=2)
    with_factors: Annotated[
        list[str], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    with_levels: Annotated[
        list[str | None], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    correlation: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    kind: Annotated[
        Literal["full", "partial"],
        NotAChoice("Reports a value or identifier from the fitted model."),
    ]


class EffectsOmittedInteraction(ClosedStrict):
    """A two-factor interaction assumed absent from a main-effects fit."""

    factors: Annotated[
        list[str], NotAChoice("Reports a value or identifier from the fitted model.")
    ] = Field(min_length=2, max_length=2)
    aliases: list[EffectsAlias]


class EffectsScreeningEffect(ClosedStrict):
    """One contrast and its position relative to Lenth's margins."""

    term: Annotated[str, NotAChoice("Names the fitted term.")]
    effect: Annotated[FiniteFloat, _SCREENING_CONTRAST]
    abs_effect: Annotated[FiniteFloat, _SCREENING_CONTRAST]
    plotting_position: Annotated[
        FiniteFloat, NotAChoice("Reports the half-normal quantile of the ordered contrast.")
    ]
    beyond_me: bool
    beyond_sme: bool
    log_effect: Annotated[FiniteFloat | None, _SCREENING_CONTRAST] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    log_abs_effect: Annotated[FiniteFloat | None, _SCREENING_CONTRAST] = Field(
        default=None, exclude_if=lambda value: value is None
    )


@choice_bearing()
class EffectsScreeningFit(ClosedStrict):
    """An exploratory fit of a saturated orthogonal two-level design."""

    kind: Literal["exploratory"]
    model_version: Annotated[int, NotAChoice("Identifies the version of the fitted model.")]
    model: EffectsModel
    scale: Annotated[
        Literal["raw", "log"], NotAChoice("Echoes the scale declared on the response.")
    ]
    test_level: FiniteFloat
    residual_df: Annotated[
        Literal[0], NotAChoice("Reports the model's residual degrees of freedom.")
    ]
    effect_count: Annotated[int, NotAChoice("Counts fitted effects outside the block term.")]
    pseudo_df: FiniteFloat
    pse: FiniteFloat
    me: FiniteFloat
    sme: FiniteFloat
    log_pse: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    log_me: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    log_sme: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    effects: list[EffectsScreeningEffect]
    omitted_interactions: list[EffectsOmittedInteraction]
