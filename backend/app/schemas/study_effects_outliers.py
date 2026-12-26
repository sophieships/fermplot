"""Available and withheld outlier tests for a study response."""

from typing import Annotated, Literal

from pydantic import Field

from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import ClosedStrict, FiniteFloat


class EffectsOutlierTest(ClosedStrict):
    """The test result for the unit with the largest absolute studentized residual."""

    kind: Annotated[
        Literal["tested"], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    unit_id: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    unit_name: Annotated[str, NotAChoice("Reports a value or identifier from the fitted model.")]
    studentized_residual: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    df: Annotated[int, NotAChoice("Reports a value or identifier from the fitted model.")]
    p_value: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    adjusted_p_value: Annotated[
        FiniteFloat, NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    significance_level: Annotated[FiniteFloat, NotAChoice("Echoes the fit's test level.")]
    flagged: Annotated[bool, NotAChoice("Reports a value or identifier from the fitted model.")]
    level_sensitive: Annotated[
        bool | None,
        NotAChoice("Reports whether level rounding changes the deleted fit's zero check."),
    ] = Field(default=None, exclude_if=lambda value: value is None)


class EffectsOutlierUnavailable(ClosedStrict):
    """The reason a fit has no outlier test result."""

    kind: Annotated[
        Literal["unavailable"], NotAChoice("Reports a value or identifier from the fitted model.")
    ]
    reason: Annotated[
        Literal[
            "insufficient_residual_df",
            "zero_residual_sum_of_squares",
            "exact_fit_without_one_unit",
            "no_defined_residuals",
            "split_plot",
        ],
        NotAChoice("Reports a value or identifier from the fitted model."),
    ]
