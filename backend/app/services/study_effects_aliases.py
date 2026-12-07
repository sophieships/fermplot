"""Correlations between omitted interaction and model contrast columns."""

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from fractions import Fraction
from itertools import combinations

import numpy as np

from app.schemas.study_effects import EffectsAlias, EffectsOmittedInteraction


def _normalize(matrix: np.ndarray) -> np.ndarray:
    centered = matrix - matrix.mean(axis=0)
    norms = np.linalg.norm(centered, axis=0)
    return np.divide(centered, norms, out=np.zeros_like(centered), where=np.ptp(matrix, axis=0) > 0)


def _numeric_contrast(levels: Sequence[str], fitted_levels: Sequence[str]) -> np.ndarray:
    numbers = {level: Fraction(level) for level in levels}
    twice_center = min(numbers.values()) + max(numbers.values())
    centered = [2 * numbers[level] - twice_center for level in fitted_levels]
    denominator = math.lcm(*(value.denominator for value in centered))
    return np.array([[int(value * denominator)] for value in centered], dtype=object)


def omitted_interactions(
    names: tuple[str, ...],
    levels: Sequence[tuple[str, ...]],
    cells: Sequence[tuple[str | None, ...]],
    tolerance: float,
    *,
    codes: Mapping[int, Mapping[str, float]],
) -> tuple[EffectsOmittedInteraction, ...]:
    """Report main-effect correlations and exact aliases between omitted interactions."""
    if len(names) < 2:
        return ()
    factors = np.array(cells)
    exact, contrasts, labels = [], [], []
    for index, values in enumerate(levels):
        if index in codes:
            at_rows = [str(cell[index]) for cell in cells]
            exact.append(_numeric_contrast(values, at_rows))
            contrasts.append(np.array([[codes[index][level]] for level in at_rows]))
            labels.append((None,))
        else:
            indicators = (factors[:, index, None] == values[1:]) * len(values) - 1
            exact.append(indicators)
            contrasts.append(indicators)
            labels.append(values[1:])
    main = _normalize(np.column_stack(contrasts))
    main_labels = [
        (name, level) for name, values in zip(names, labels, strict=True) for level in values
    ]
    groups: dict[tuple[int, ...], list[tuple[EffectsOmittedInteraction, list[str | None], int]]] = (
        defaultdict(list)
    )
    omitted = []
    for a, b in combinations(range(len(names)), 2):
        interaction = EffectsOmittedInteraction(factors=[names[a], names[b]], aliases=[])
        omitted.append(interaction)
        for i, level_a in enumerate(labels[a]):
            products = contrasts[a][:, i, None] * contrasts[b]
            correlations = main.T @ _normalize(products)
            exact_products = exact[a][:, i, None] * exact[b]
            for j, level_b in enumerate(labels[b]):
                pair = [level_a, level_b]
                for index in np.flatnonzero(np.abs(correlations[:, j]) > tolerance):
                    name, level = main_labels[index]
                    r = float(correlations[index, j])
                    full = abs(r) >= 1 - tolerance
                    interaction.aliases.append(
                        EffectsAlias(
                            levels=pair,
                            with_factors=[name],
                            with_levels=[level],
                            correlation=float(np.sign(r)) if full else r,
                            kind="full" if full else "partial",
                        )
                    )
                column = exact_products[:, j]
                centered = len(column) * column - column.sum()
                nonzero = np.flatnonzero(centered)
                if nonzero.size == 0:
                    continue
                sign = int(np.sign(centered[nonzero[0]]))
                key = tuple(centered // (sign * math.gcd(*centered)))
                for other, other_pair, other_sign in groups[key]:
                    if other.factors != interaction.factors:
                        other.aliases.append(
                            EffectsAlias(
                                levels=other_pair,
                                with_factors=interaction.factors,
                                with_levels=pair,
                                correlation=float(sign * other_sign),
                                kind="full",
                            )
                        )
                groups[key].append((interaction, pair, sign))
    return tuple(omitted)
