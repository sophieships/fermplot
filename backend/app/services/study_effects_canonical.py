"""Find stationary points of fitted quadratic Effects surfaces."""

from collections.abc import Collection, Sequence
from decimal import Decimal, localcontext
from typing import Literal

import numpy as np

from app.schemas.study_effects import (
    EffectsCanonicalAnalysis,
    EffectsNumericCoding,
    EffectsStationaryCoordinate,
    EffectsStationarySurface,
)
from app.services.study_effects_design import EffectsDesign

TOLERANCE = 1e-9


def _coordinate(
    factor: str, coding: EffectsNumericCoding, coded: float, levels: Collection[float]
) -> EffectsStationaryCoordinate:
    with localcontext() as context:
        context.prec += len(coding.center.as_tuple().digits)
        natural = coding.half_range.fma(Decimal(str(coded)), coding.center)
    return EffectsStationaryCoordinate(
        factor=factor,
        coded=coded,
        natural=natural,
        in_range=min(levels) - TOLERANCE <= coded <= max(levels) + TOLERANCE,
    )


def canonical_analysis(
    design: EffectsDesign, beta: np.ndarray, cells: Sequence[tuple[str, ...]]
) -> EffectsCanonicalAnalysis | None:
    """Classify a quadratic and solve for its stationary point at each categorical cell."""
    numeric = tuple(design.codes)
    if len(numeric) < 2:
        return None
    coefficients = {term: beta[design.columns(i)] for i, term in enumerate(design.terms)}
    linear = np.array([coefficients[i,][0] for i in numeric])
    quadratic = np.array(
        [
            [coefficients[min(i, j), max(i, j)][0] / (1 if i == j else 2) for j in numeric]
            for i in numeric
        ]
    )
    eigenvalues = np.linalg.eigvalsh(quadratic)
    classification: Literal["maximum", "minimum", "saddle", "ridge"]
    if min(abs(eigenvalues)) <= TOLERANCE:
        classification = "ridge"
    elif eigenvalues[-1] < 0:
        classification = "maximum"
    elif eigenvalues[0] > 0:
        classification = "minimum"
    else:
        classification = "saddle"
    surfaces = []
    for cell in cells:
        point = None
        if classification != "ridge":
            slope = linear.copy()
            for category, level in zip(design.categorical, cell, strict=True):
                column = design.variables[category].index(level)
                if column:
                    slope += [
                        coefficients[min(i, category), max(i, category)][column - 1]
                        for i in numeric
                    ]
            point = []
            for i, coded in zip(numeric, np.linalg.solve(2 * quadratic, -slope), strict=True):
                factor = design.factors[i - design.offset]
                coding = design.coding[factor]
                assert isinstance(coding, EffectsNumericCoding)
                point.append(_coordinate(factor, coding, float(coded), design.codes[i].values()))
        surfaces.append(EffectsStationarySurface(levels=list(cell), stationary_point=point))
    return EffectsCanonicalAnalysis(
        classification=classification, eigenvalues=eigenvalues.tolist(), surfaces=surfaces
    )
