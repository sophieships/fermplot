"""Correlations between omitted interaction and model contrast columns."""

from collections import defaultdict
from collections.abc import Sequence
from itertools import combinations

import numpy as np

from app.schemas.study_effects import EffectsAlias, EffectsOmittedInteraction


def _normalize(matrix: np.ndarray) -> np.ndarray:
    centered = matrix - matrix.mean(axis=0)
    norms = np.linalg.norm(centered, axis=0)
    return np.divide(centered, norms, out=np.zeros_like(centered), where=np.ptp(matrix, axis=0) > 0)


def omitted_interactions(
    names: tuple[str, ...],
    levels: Sequence[tuple[str, ...]],
    cells: Sequence[tuple[str | None, ...]],
    tolerance: float,
) -> tuple[EffectsOmittedInteraction, ...]:
    """Report main-effect correlations and exact aliases between omitted interactions."""
    if len(names) < 2:
        return ()
    factors = np.array(cells)
    contrasts = [
        (factors[:, index, None] == values[1:]) * len(values) - 1
        for index, values in enumerate(levels)
    ]
    main = _normalize(np.column_stack(contrasts))
    main_labels = [
        (name, level) for name, values in zip(names, levels, strict=True) for level in values[1:]
    ]
    groups: dict[bytes, list[tuple[EffectsOmittedInteraction, list[str], int]]] = defaultdict(list)
    omitted = []
    for a, b in combinations(range(len(names)), 2):
        interaction = EffectsOmittedInteraction(factors=[names[a], names[b]], aliases=[])
        omitted.append(interaction)
        for i, level_a in enumerate(levels[a][1:]):
            products = contrasts[a][:, i, None] * contrasts[b]
            correlations = main.T @ _normalize(products)
            for j, level_b in enumerate(levels[b][1:]):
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
                column = products[:, j]
                # Integer centering keeps exact aliases independent of rounding.
                centered = len(column) * column - column.sum()
                nonzero = np.flatnonzero(centered)
                if nonzero.size == 0:
                    continue
                sign = int(np.sign(centered[nonzero[0]]))
                key = (centered // (sign * np.gcd.reduce(centered))).tobytes()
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
