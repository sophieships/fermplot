"""Term tests and between-plot error reported by Effects."""

from typing import Annotated

from pydantic import Field

from app.core.study_levels import FactorStratum
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import ClosedStrict, FiniteFloat


class EffectsTerm(ClosedStrict):
    """One term's nested test; ``factors`` is empty for the block."""

    factors: Annotated[
        list[str], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    sum_of_squares: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    numerator_df: Annotated[int, NotAChoice("Reports a value or identifier from the fitted model.")]
    denominator_df: Annotated[
        int, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    f_statistic: Annotated[
        FiniteFloat | None, NotAChoice("Reports a value or identifier from the fitted model.")
    ] = Field(description="Null when the error sum of squares is exactly zero.")
    p_value: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    resolved: Annotated[bool, NotAChoice("Reports a value or identifier from the fitted model.")]
    level_sensitive: Annotated[
        bool, NotAChoice("Identifies a result sensitive to rounding the entered levels.")
    ] = Field(default=False, exclude_if=lambda value: not value)
    error_stratum: Annotated[
        FactorStratum | None, NotAChoice("Names the term's denominator stratum.")
    ] = Field(default=None, exclude_if=lambda value: value is None)


class EffectsWholePlotError(ClosedStrict):
    """Between-plot error after adjustment for whole-plot treatment terms."""

    sum_of_squares: Annotated[FiniteFloat, NotAChoice("Reports the whole-plot error.")]
    df: Annotated[int, NotAChoice("Reports the whole-plot error degrees of freedom.")]
