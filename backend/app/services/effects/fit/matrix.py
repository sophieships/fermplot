"""Build and check the Effects model matrix on a set of design cells."""

from bisect import bisect_left
from dataclasses import dataclass
from enum import StrEnum
from itertools import product

import numpy as np

from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.ols import unsupported_term


class RefusalReason(StrEnum):
    """Closed stable codes for every way the model declines to give a number."""

    UNDECLARED_REPLICATES = "undeclared_replicates"
    NON_FINITE_RESPONSE = "non_finite_response"
    NON_POSITIVE_RESPONSE = "non_positive_response"
    SINGLE_LEVEL_FACTOR = "single_level_factor"
    EMPTY_CELL = "empty_cell"
    NO_RESIDUAL_DEGREES_OF_FREEDOM = "no_residual_degrees_of_freedom"
    RANK_DEFICIENT = "rank_deficient"
    OMITTED_FACTOR_CONFOUNDED = "omitted_factor_confounded"
    INTERACTION_NOT_ESTIMABLE = "interaction_not_estimable"
    COMPARISON_FAMILY_TOO_LARGE = "comparison_family_too_large"
    SPLIT_PLOT_WHOLE_FACTOR_VARIES = "split_plot_whole_factor_varies"
    SPLIT_PLOT_UNEQUAL_SIZE = "split_plot_unequal_size"
    SPLIT_PLOT_MISSING_UNIT = "split_plot_missing_unit"
    SPLIT_PLOT_FACTOR_STRATA = "split_plot_factor_strata"
    SPLIT_PLOT_REQUIRES_ALL_FACTORS = "split_plot_requires_all_factors"
    SPLIT_PLOT_WITH_BLOCKS = "split_plot_with_blocks"
    SPLIT_PLOT_UNBALANCED_TREATMENTS = "split_plot_unbalanced_treatments"
    SPLIT_PLOT_NO_ERROR_DF = "split_plot_no_error_df"
    SPLIT_PLOT_QUADRATIC_NOT_ESTIMABLE = "split_plot_quadratic_not_estimable"


@dataclass(frozen=True, slots=True)
class Refusal:
    """Why there is no number, with the unit or the term and levels that decided it.

    ``factors`` is empty when the block decided it, and ``levels`` then holds the block.
    """

    reason: RefusalReason
    unit_id: str | None = None
    factors: tuple[str, ...] = ()
    levels: tuple[Level, ...] = ()


def _design_refusal(design: EffectsDesign, cells: list[tuple[Level, ...]]) -> Refusal | None:
    for index in range(design.offset, len(design.variables)):
        if len(design.variables[index]) < 2:
            return Refusal(RefusalReason.SINGLE_LEVEL_FACTOR, factors=design.names([index]))
    for term in design.terms:
        if any(v in design.codes for v in term):
            continue
        seen = {tuple(cell[v] for v in term) for cell in cells}
        for combo in product(*(design.variables[v] for v in term)):
            if combo not in seen:
                return Refusal(RefusalReason.EMPTY_CELL, factors=design.names(term), levels=combo)
    return None


def model_matrix(design: EffectsDesign, cells: list[tuple[Level, ...]]) -> np.ndarray | Refusal:
    """Return an estimable matrix with residual degrees of freedom or its refusal."""
    refusal = _design_refusal(design, cells)
    if refusal is not None:
        return refusal
    if len(cells) <= design.ends[-1]:
        return Refusal(RefusalReason.NO_RESIDUAL_DEGREES_OF_FREEDOM)
    x = design_matrix(design, cells)
    index = unsupported_term(x, design.ends)
    if index is not None:
        return Refusal(RefusalReason.RANK_DEFICIENT, factors=design.names(design.terms[index]))
    return x


def design_matrix(
    design: EffectsDesign, cells: list[tuple[Level, ...]], *, through: int | None = None
) -> np.ndarray:
    """Evaluate the selected terms at each cell."""
    return np.array([design.row(dict(enumerate(cell)), through=through) for cell in cells])


def interaction_refusal(design: EffectsDesign, cells: list[tuple[Level, ...]]) -> Refusal | None:
    """Name a deficient main term before attributing failure to an interaction."""
    first = len(design.variables)
    if first == len(design.terms) or any(len(levels) < 2 for levels in design.levels):
        return None
    through = bisect_left(design.ends, len(cells))
    if through < first:
        return Refusal(
            RefusalReason.INTERACTION_NOT_ESTIMABLE, factors=design.names(design.terms[first])
        )
    x = design_matrix(design, cells, through=through)
    index = unsupported_term(x, design.ends)
    assert index is not None
    reason = (
        RefusalReason.RANK_DEFICIENT if index < first else RefusalReason.INTERACTION_NOT_ESTIMABLE
    )
    return Refusal(reason, factors=design.names(design.terms[index]))
