"""Find stationary points of fitted quadratic Effects surfaces."""

from collections.abc import Mapping, Sequence
from typing import Literal

import numpy as np

from app.schemas.study_effects import EffectsNumericCoding
from app.schemas.study_effects_candidates import (
    EffectsCanonicalAnalysis,
    EffectsStationaryCoordinate,
    EffectsStationarySurface,
)
from app.services.effects.fit.design import EffectsDesign, natural_value, planned_value
from app.services.effects.fit.ols import EffectsOLS

COORDINATE_TOLERANCE = 1e-9
RIDGE_RELATIVE_TOLERANCE = 1e-9


def _coordinate(
    factor: str, coding: EffectsNumericCoding, coded: float, codes: Mapping[str, float]
) -> EffectsStationaryCoordinate:
    levels = codes.values()
    return EffectsStationaryCoordinate(
        factor=factor,
        coded=coded,
        natural=planned_value(codes, coded, natural_value(coding, coded)),
        in_range=(
            min(levels) - COORDINATE_TOLERANCE <= coded <= max(levels) + COORDINATE_TOLERANCE
        ),
    )


def surface_coefficients(design: EffectsDesign, fit: EffectsOLS) -> np.ndarray:
    """Avoid subtracting rounded category slopes when a flatter cell needs the low bits."""
    if design.codes and design.categorical:
        return np.array(fit.boundary.coefficients())
    return fit.beta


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
        slopes.append(slope.astype(float))
    return quadratic.astype(float), slopes


def curvature_scale(quadratic: np.ndarray, slopes: Sequence[np.ndarray]) -> float:
    """Shared curvature is resolvable if even the flattest cell resolves it."""
    return float(max(abs(quadratic).max(), min(abs(slope).max() for slope in slopes)))


def surface_scale(
    design: EffectsDesign, fit: EffectsOLS, cells: Sequence[tuple[str, ...]]
) -> float:
    """Normalize limit slacks by numeric coefficients after applying category offsets."""
    beta = fit.beta
    if design.categorical and any((i, i) in design.terms for i in design.codes):
        beta = surface_coefficients(design, fit)
        quadratic, slopes = quadratic_coefficients(design, beta, cells)
        quadratic[np.triu_indices(len(quadratic), 1)] *= 2
        return float(max(abs(quadratic).max(), np.abs(slopes).max()))
    columns = [
        column
        for index, term in enumerate(design.terms)
        if any(variable in design.codes for variable in term)
        for column in design.columns(index)
    ]
    return float(np.abs(beta[columns]).max())


def is_ridge(eigenvalues: np.ndarray, *, scale: float, floor: float) -> bool:
    """Return whether the curvature matrix is numerically rank deficient."""
    magnitudes = np.abs(eigenvalues)
    strongest = float(magnitudes.max())
    weakest = float(magnitudes.min())
    return (
        weakest <= max(floor, RIDGE_RELATIVE_TOLERANCE * strongest)
        or strongest <= RIDGE_RELATIVE_TOLERANCE * scale
    )


def stationary_point(linear: np.ndarray, quadratic: np.ndarray) -> np.ndarray:
    """Return the stationary coordinates of a nonsingular quadratic."""
    return np.linalg.solve(2 * quadratic, -linear)


def canonical_analysis(
    design: EffectsDesign, beta: np.ndarray, cells: Sequence[tuple[str, ...]], *, floor: float
) -> EffectsCanonicalAnalysis | None:
    """Classify a quadratic and solve for its stationary point at each categorical cell."""
    numeric = tuple(design.codes)
    if len(numeric) < 2:
        return None
    quadratic, slopes = quadratic_coefficients(design, beta, cells)
    eigenvalues = np.linalg.eigvalsh(quadratic)
    classification: Literal["maximum", "minimum", "saddle", "ridge"]
    if is_ridge(eigenvalues, scale=curvature_scale(quadratic, slopes), floor=floor):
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
                point.append(_coordinate(factor, coding, float(coded), design.codes[i]))
        surfaces.append(EffectsStationarySurface(levels=list(cell), stationary_point=point))
    return EffectsCanonicalAnalysis(
        classification=classification, eigenvalues=eigenvalues.tolist(), surfaces=surfaces
    )
