"""Exploratory screening results and the design's omitted interaction aliases."""

from typing import Annotated, Literal

from pydantic import Field

from app.schemas.analysis_plans import EffectsModel
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict, FiniteFloat

_SCREENING_CONTRAST = NotAChoice("Reports a fitted contrast on the named scale.")
_ALIAS = NotAChoice("Reports the sensitivity of the fitted design to an omitted term.")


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


class EffectsAliasShift(ClosedStrict):
    """Coefficient change per unit of the omitted coded term."""

    factor: Annotated[str | None, _ALIAS]
    level: Annotated[str | None, _ALIAS]
    second_factor: Annotated[str | None, _ALIAS] = Field(
        default=None, exclude_if=lambda v: v is None
    )
    second_level: Annotated[str | None, _ALIAS] = Field(
        default=None, exclude_if=lambda v: v is None
    )
    coefficient: Annotated[FiniteFloat, _ALIAS]
    correlation: Annotated[FiniteFloat | None, _ALIAS]


class EffectsAliasProjection(ClosedStrict):
    """One omitted column projected onto the fitted model, including intercept and blocks."""

    levels: Annotated[list[str | None], _ALIAS] = Field(min_length=1, max_length=2)
    exactly_confounded: Annotated[bool, _ALIAS]
    shifts: list[EffectsAliasShift]


class EffectsAliasDiagnostics(ClosedStrict):
    """Pairwise aliases and conditional projections on one set of units."""

    aliases: list[EffectsAlias]
    projections: list[EffectsAliasProjection] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )


class EffectsOmittedMainEffect(EffectsAliasDiagnostics):
    """An excluded factor's contribution to the selected model."""

    factors: Annotated[list[str], _ALIAS] = Field(min_length=1, max_length=1)
    planned: EffectsAliasDiagnostics | None = Field(default=None, exclude_if=lambda v: v is None)


class EffectsOmittedSquare(EffectsAliasDiagnostics):
    """An excluded numeric factor squared, identified by its repeated name."""

    factors: Annotated[list[str], _ALIAS] = Field(min_length=2, max_length=2)
    planned: EffectsAliasDiagnostics | None = Field(default=None, exclude_if=lambda v: v is None)


class EffectsOmittedInteraction(EffectsAliasDiagnostics):
    """A two-factor interaction assumed absent from the fit."""

    factors: Annotated[
        list[str], NotAChoice("Reports a value or identifier from the fitted model.")
    ] = Field(min_length=2, max_length=2)
    planned: EffectsAliasDiagnostics | None = Field(default=None, exclude_if=lambda v: v is None)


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
    planned_units: Annotated[int | None, _ALIAS] = Field(
        default=None, exclude_if=lambda v: v is None
    )
    fitted_units: Annotated[int | None, _ALIAS] = Field(
        default=None, exclude_if=lambda v: v is None
    )
    pseudo_df: FiniteFloat
    pse: FiniteFloat
    me: FiniteFloat
    sme: FiniteFloat
    log_pse: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    log_me: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    log_sme: FiniteFloat | None = Field(default=None, exclude_if=lambda value: value is None)
    effects: list[EffectsScreeningEffect]
    omitted_interactions: list[EffectsOmittedInteraction]
