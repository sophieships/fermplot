"""Calculate fitted means and intervals over grids of factor levels."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product

from app.services.study_effects_design import EffectsDesign, Level
from app.services.study_effects_ols import EffectsOLS


@dataclass(frozen=True, slots=True)
class CellMean:
    """The model's mean of one combination of factor levels, averaged over the blocks."""

    levels: tuple[str, ...]
    units: int
    estimate: float
    low: float
    high: float

    @property
    def run(self) -> bool:
        """Whether this cell has a fitted unit."""
        return self.units > 0


def fitted_cell_means(
    design: EffectsDesign,
    fit: EffectsOLS,
    cells: Sequence[tuple[Level, ...]],
    variables: tuple[int, ...],
) -> tuple[CellMean, ...]:
    """Estimate each cell mean and interval using the requested factor levels."""
    counts = Counter(tuple(cell[i] for i in variables) for cell in cells)
    return tuple(
        CellMean(
            levels,
            counts[levels],
            *fit.interval(design.row(dict(zip(variables, levels, strict=True)))),
        )
        for levels in product(*(design.levels[i - design.offset] for i in variables))
    )
