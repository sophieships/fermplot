"""Check whether rounding the planned levels supplies the error in a deleted fit."""

from collections.abc import Sequence
from fractions import Fraction

import numpy as np

from app.services.effects.fit.design import EffectsDesign, Level
from app.services.effects.fit.level_sensitivity import (
    _entered_rows,
    _EnteredDesign,
    entered_boundary,
)
from app.services.effects.fit.measurements import response_floor
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.refinement import vector_norm
from app.services.effects.fit.replicate_cycles import Replicates


def deletion_sensitivity(
    design: EffectsDesign,
    cells: Sequence[tuple[Level, ...]],
    fit: EffectsOLS,
    index: int,
    retained: Replicates | None,
) -> bool | None:
    """Check the named unit's positive deleted RSS on stored and entered levels.

    Return None if the comparison is unavailable or the exact stored calculation
    disagrees with the reported positive residual.
    """
    if not design.has_rounded_terms:
        return False
    if fit.x.shape[1] > 32 or fit.means is None:
        return None
    rows = _entered_rows(
        _EnteredDesign(design), [cell for i, cell in enumerate(cells) if i != index]
    )
    if rows is None:
        return None
    if retained is None:
        _, retained = fit.retained_response(index)
        if retained is None:
            return None
    # Replicate variation precludes a zero residual on either set of rows.
    if retained.variation:
        return False
    means = retained.means
    x = np.delete(fit.x, index, axis=0)
    y = means.centered
    floor = response_floor(x, y, vector_norm(y - y.mean()), means.spacing)
    stored = entered_boundary(x, means, fit.df - 1)
    if stored is None or stored.residual is None:
        return None
    if min(stored.residual) <= (Fraction(floor) * stored.scale) ** 2:
        return None

    checked = entered_boundary(rows, means, fit.df - 1)
    if checked is None or checked.residual is None:
        return None
    return min(checked.residual) <= (Fraction(floor) * checked.scale) ** 2
