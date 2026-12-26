"""Type II tests of the terms in an Effects model."""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from app.core.study_levels import FactorStratum
from app.services.effects.fit.design import EffectsDesign
from app.services.effects.fit.margins import exact_level_sum
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.refinement import UnrepresentableSum


@dataclass(frozen=True, slots=True)
class TermTest:
    """One term against the model without it and without the terms that contain it.

    ``factors`` is empty for the block. The denominator is the full model's residual.
    """

    factors: tuple[str, ...]
    sum_of_squares: float
    numerator_df: int
    denominator_df: int
    f_statistic: float
    p_value: float
    resolved: bool
    error_stratum: FactorStratum | None = None
    exact: bool = False


def term_tests(
    design: EffectsDesign,
    fit: EffectsOLS,
    *,
    whole: EffectsOLS | None = None,
    whole_factors: frozenset[str] = frozenset(),
) -> tuple[TermTest, ...]:
    """Test each term after excluding its strict monomial multiples.

    Raises:
        OverflowError: A term with positive error variance has an unreportable F statistic.
    """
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
        if error.rss > 0 and not math.isfinite(f_statistic):
            raise OverflowError("Term F statistic exceeds the reporting range")
        tests.append(
            TermTest(
                factors=names,
                sum_of_squares=sum_of_squares,
                numerator_df=len(columns),
                denominator_df=error.df,
                f_statistic=f_statistic,
                p_value=p_value,
                resolved=p_value < fit.test_level,
                error_stratum=stratum,
                exact=error.rss == 0,
            )
        )
    return tuple(tests)


def align_with_contrasts(
    design: EffectsDesign,
    fit: EffectsOLS,
    tests: Sequence[TermTest],
    contrast_fit: Callable[[str | None], EffectsOLS] | None = None,
) -> tuple[TermTest, ...]:
    """Make a balanced term without error zero exactly when all its levels tie.

    Any change is detected there, but the numerical zero of a projection grows with the
    replicate count and with other readings. The marginal means decide instead.

    Raises:
        UnrepresentableSum: a change is too small for its mean square.
    """
    aligned = []
    for term, test in zip(design.terms, tests, strict=True):
        if test.exact and len(term) == 1:
            error = contrast_fit(design.factor(term[0])) if contrast_fit is not None else fit
            between = exact_level_sum(design, fit, error, term[0])
            if between is not None and bool(between) != bool(test.sum_of_squares):
                total = float(between)
                if between and total / test.numerator_df == 0:
                    raise UnrepresentableSum
                test = replace(
                    test,
                    sum_of_squares=total,
                    f_statistic=math.inf if between else 0.0,
                    p_value=0.0 if between else 1.0,
                    resolved=bool(between),
                )
        aligned.append(test)
    return tuple(aligned)
