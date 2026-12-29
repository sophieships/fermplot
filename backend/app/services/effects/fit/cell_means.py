"""Calculate fitted means and intervals over grids of factor levels."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product

from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.ols import EffectsOLS


@dataclass(frozen=True, slots=True)
class CellMean:
    """The model's mean of one combination of factor levels, averaged over the blocks."""

    levels: tuple[str, ...]
    units: int
    estimate: float
    low: float | None
    high: float | None

    @property
    def run(self) -> bool:
        """Whether this cell has a fitted unit."""
        return self.units > 0


def _cell_grid(
    design: EffectsDesign,
    fit: EffectsOLS,
    cells: Sequence[tuple[Level, ...]],
    variables: tuple[int, ...],
) -> tuple[CellMean, ...]:
    counts = Counter(tuple(cell[i] for i in variables) for cell in cells)
    return tuple(
        CellMean(
            levels,
            counts[levels],
            *fit.marginal_interval(design, dict(zip(variables, levels, strict=True))),
        )
        for levels in product(*(design.levels[i - design.offset] for i in variables))
    )


def fitted_cell_means(
    design: EffectsDesign,
    fit: EffectsOLS,
    cells: Sequence[tuple[Level, ...]],
    interaction_pairs: Sequence[tuple[int, int]],
) -> tuple[tuple[CellMean, ...], dict[tuple[str, str], tuple[CellMean, ...]]]:
    """Return the categorical cell means and each separate two-factor grid."""
    return _cell_grid(design, fit, cells, design.categorical), {
        (design.factors[a - design.offset], design.factors[b - design.offset]): _cell_grid(
            design, fit, cells, (a, b)
        )
        for a, b in interaction_pairs
    }
