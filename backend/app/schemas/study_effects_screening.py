"""Exploratory screening results and the design's omitted interaction aliases."""

from typing import Annotated, Literal

from pydantic import Field

from app.schemas.analysis_plans import EffectsModel
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import ClosedStrict, FiniteFloat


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

    term: str
    effect: FiniteFloat
    abs_effect: FiniteFloat
    plotting_position: FiniteFloat
    beyond_me: bool
    beyond_sme: bool
    log_effect: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    log_abs_effect: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)


class EffectsScreeningFit(ClosedStrict):
    """An exploratory fit of a saturated orthogonal two-level design."""

    kind: Literal["exploratory"]
    model_version: int
    model: EffectsModel
    scale: Literal["raw", "log"]
    test_level: FiniteFloat
    residual_df: Literal[0]
    effect_count: int
    pseudo_df: FiniteFloat
    pse: FiniteFloat
    me: FiniteFloat
    sme: FiniteFloat
    log_pse: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    log_me: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    log_sme: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    effects: list[EffectsScreeningEffect]
    omitted_interactions: list[EffectsOmittedInteraction]
