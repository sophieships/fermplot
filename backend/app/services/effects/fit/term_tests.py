"""Type II tests of the terms in an Effects model."""

from dataclasses import dataclass

from app.core.study_levels import FactorStratum
from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.ols import EffectsOLS


@dataclass(frozen=True, slots=True)
class TermTest:
    """One term against the model without it and without the terms that contain it.

    ``factors`` is empty for the block. The denominator is the full model's residual.
    ``f_statistic``, ``p_value``, and ``resolved`` are ``None`` when the error stratum
    has no measurable residual variation.
    """

    factors: tuple[str, ...]
    sum_of_squares: float
    numerator_df: int
    denominator_df: int
    f_statistic: float | None
    p_value: float | None
    resolved: bool | None
    error_stratum: FactorStratum | None = None


def term_tests(
    design: EffectsDesign,
    fit: EffectsOLS,
    *,
    whole: EffectsOLS | None = None,
    whole_factors: frozenset[str] = frozenset(),
) -> tuple[TermTest, ...]:
    """Test each term after excluding its strict monomial multiples."""
    tests = []
    for index, term in enumerate(design.terms):
        reduced = [0] + [
            column
            for other_index, other in enumerate(design.powers)
            if not design.powers[index] <= other
            for column in design.columns(other_index)
        ]
        columns = design.columns(index)
        names = design.names(term)
        error = whole if whole is not None and whole_factors.issuperset(names) else fit
        stratum: FactorStratum | None = None
        if whole is not None:
            stratum = "sub_plot" if error is fit else "whole_plot"
        sum_of_squares, f_statistic, p_value = error.nested_test(reduced, columns, error)
        tests.append(
            TermTest(
                names,
                sum_of_squares,
                len(columns),
                error.df,
                f_statistic,
                p_value,
                None if p_value is None else p_value < fit.test_level,
                stratum,
            )
        )
    return tuple(tests)
