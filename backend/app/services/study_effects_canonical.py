"""Find stationary points of fitted quadratic Effects surfaces."""

from collections.abc import Collection, Sequence
from typing import Literal

import numpy as np

from app.schemas.study_effects import (
    EffectsCanonicalAnalysis,
    EffectsNumericCoding,
    EffectsStationaryCoordinate,
    EffectsStationarySurface,
)
from app.services.study_effects_design import EffectsDesign, natural_value

TOLERANCE = 1e-9


def _coordinate(
    factor: str, coding: EffectsNumericCoding, coded: float, levels: Collection[float]
) -> EffectsStationaryCoordinate:
    return EffectsStationaryCoordinate(
        factor=factor,
        coded=coded,
        natural=natural_value(coding, coded),
        in_range=min(levels) - TOLERANCE <= coded <= max(levels) + TOLERANCE,
    )


def quadratic_coefficients(
    design: EffectsDesign, beta: np.ndarray, cells: Sequence[tuple[str, ...]]
) -> tuple[np.ndarray, list[np.ndarray]]:
    """Return the quadratic matrix and the linear coefficients at each categorical cell."""
    numeric = tuple(design.codes)
    coefficients = {term: beta[design.columns(i)] for i, term in enumerate(design.terms)}
    linear = np.array([coefficients[i,][0] for i in numeric])
    quadratic = np.array(
        [
            [coefficients[min(i, j), max(i, j)][0] / (1 if i == j else 2) for j in numeric]
            for i in numeric
        ]
    )
    slopes = []
    for cell in cells:
        slope = linear.copy()
        for category, level in zip(design.categorical, cell, strict=True):
            column = design.variables[category].index(level)
            if column:
                slope += [
                    coefficients[min(i, category), max(i, category)][column - 1] for i in numeric
                ]
        slopes.append(slope)
    return quadratic, slopes


def is_ridge(eigenvalues: np.ndarray) -> bool:
    """Return whether any curvature direction is flat within the fit's tolerance."""
    return min(np.abs(eigenvalues), default=0.0) <= TOLERANCE


def stationary_point(linear: np.ndarray, quadratic: np.ndarray) -> np.ndarray:
    """Return the stationary coordinates of a nonsingular quadratic."""
    return np.linalg.solve(2 * quadratic, -linear)


def canonical_analysis(
    design: EffectsDesign, beta: np.ndarray, cells: Sequence[tuple[str, ...]]
) -> EffectsCanonicalAnalysis | None:
    """Classify a quadratic and solve for its stationary point at each categorical cell."""
    numeric = tuple(design.codes)
    if len(numeric) < 2:
        return None
    quadratic, slopes = quadratic_coefficients(design, beta, cells)
    eigenvalues = np.linalg.eigvalsh(quadratic)
    classification: Literal["maximum", "minimum", "saddle", "ridge"]
    if is_ridge(eigenvalues):
        classification = "ridge"
    elif eigenvalues[-1] < 0:
        classification = "maximum"
    elif eigenvalues[0] > 0:
        classification = "minimum"
    else:
        classification = "saddle"
    surfaces = []
    for cell, slope in zip(cells, slopes, strict=True):
        point = None
        if classification != "ridge":
            point = []
            for i, coded in zip(numeric, stationary_point(slope, quadratic), strict=True):
                factor = design.factors[i - design.offset]
                coding = design.coding[factor]
                assert isinstance(coding, EffectsNumericCoding)
                point.append(_coordinate(factor, coding, float(coded), design.codes[i].values()))
        surfaces.append(EffectsStationarySurface(levels=list(cell), stationary_point=point))
    return EffectsCanonicalAnalysis(
        classification=classification, eigenvalues=eigenvalues.tolist(), surfaces=surfaces
    )
