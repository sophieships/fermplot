"""Find stationary points of fitted quadratic Effects surfaces."""

from collections.abc import Mapping, Sequence
from fractions import Fraction

import numpy as np

from app.schemas.study_effects import EffectsNumericCoding
from app.schemas.study_effects_candidates import (
    EffectsCanonicalAnalysis,
    EffectsStationaryCoordinate,
    EffectsStationarySurface,
    SurfaceClass,
)
from app.services.effects.fit.design import EffectsDesign, natural_value, planned_value
from app.services.effects.fit.level_sensitivity import EnteredFit
from app.services.effects.fit.term_precision import BoundaryTest

COORDINATE_TOLERANCE = 1e-9
RIDGE_RELATIVE_TOLERANCE = 1e-9
# Relative to the strongest curvature. It exceeds the error of the eigenvalue solver by two
# orders of magnitude and stays far below the ridge tolerance.
_EIGENVALUE_ROUNDING = 2.0**-44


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


def quadratic_coefficients(
    design: EffectsDesign, beta: np.ndarray | list[Fraction], cells: Sequence[tuple[str, ...]]
) -> tuple[np.ndarray, list[np.ndarray]]:
    """Round the slopes only after adding every contribution in each category."""
    quadratic, slopes = _coefficients(design, np.asarray(beta), cells)
    return quadratic.astype(float), [slope.astype(float) for slope in slopes]


def _coefficients(
    design: EffectsDesign, beta: np.ndarray, cells: Sequence[tuple[str, ...]]
) -> tuple[np.ndarray, list[np.ndarray]]:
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


def curvature_scale(quadratic: np.ndarray, slopes: Sequence[np.ndarray]) -> float | Fraction:
    """Return the largest coefficient of the numeric factors at the flattest categorical cell.

    Every cell has the same curvature, so one cell with small coefficients is enough to
    resolve it.
    """
    return max(abs(quadratic).max(), min(abs(slope).max() for slope in slopes))


def _surface_columns(design: EffectsDesign) -> list[int]:
    """Return the columns of the terms with a numeric factor."""
    return [
        column
        for index, term in enumerate(design.terms)
        if any(variable in design.codes for variable in term)
        for column in design.columns(index)
    ]


def surface_scale(design: EffectsDesign, beta: np.ndarray) -> float:
    """Return the largest magnitude among coefficients of terms with a numeric factor."""
    return float(np.abs(beta[_surface_columns(design)]).max())


def is_ridge(eigenvalues: np.ndarray, *, scale: float, floor: float, error: float = 0.0) -> bool:
    """Return whether the curvature matrix is numerically rank deficient.

    A positive ``error`` requires this for every change of the eigenvalues and the scale up to
    that size. A negative one asks whether any such change could make it so.
    """
    magnitudes = np.abs(eigenvalues)
    strongest = float(magnitudes.max())
    weakest = float(magnitudes.min())
    return weakest + error <= max(
        floor, RIDGE_RELATIVE_TOLERANCE * (strongest - error)
    ) or strongest + error <= RIDGE_RELATIVE_TOLERANCE * (scale - error)


def _classify(
    eigenvalues: np.ndarray, *, scale: float, floor: float, error: float = 0.0
) -> SurfaceClass | None:
    """Classify ascending eigenvalues, or return nothing if the error could change the class."""
    ridge = is_ridge(eigenvalues, scale=scale, floor=floor, error=error)
    if ridge != is_ridge(eigenvalues, scale=scale, floor=floor, error=-error):
        return None
    if ridge:
        return "ridge"
    if eigenvalues[-1] < 0:
        return "maximum"
    return "minimum" if eigenvalues[0] > 0 else "saddle"


def _exact_classes(
    design: EffectsDesign,
    boundary: BoundaryTest,
    widths: Sequence[int],
    cells: Sequence[tuple[str, ...]],
    floor: float,
) -> list[SurfaceClass | None]:
    """Classify the exact coefficients of the represented and any recorded readings.

    ``widths`` holds the constant that multiplies each column of the rows. The coefficients
    are divided by their scale before they are rounded, so none can overflow.
    """
    beta, determinant = boundary.full
    units = boundary.widths * np.array(widths, dtype=object)
    classes: list[SurfaceClass | None] = []
    for numerators in (beta * units[:, None]).T.tolist():
        coefficients = np.array(
            [Fraction(v, determinant * boundary.scale) for v in numerators], dtype=object
        )
        quadratic, slopes = _coefficients(design, coefficients, cells)
        scale = curvature_scale(quadratic, slopes)
        unit = max(scale, Fraction(floor)) or Fraction(1)
        eigenvalues = np.linalg.eigvalsh((quadratic / unit).astype(float))
        classes.append(
            _classify(
                eigenvalues,
                scale=float(scale / unit),
                floor=float(Fraction(floor) / unit),
                error=_EIGENVALUE_ROUNDING * float(np.abs(eigenvalues).max()),
            )
        )
    return classes


def _entered_class(
    entered: EnteredFit,
    cells: Sequence[tuple[str, ...]],
    reported: SurfaceClass,
    eigenvalues: np.ndarray,
    *,
    scale: float,
    floor: float,
) -> SurfaceClass | None:
    """Return the class on the entered levels if rounding them is what changes it.

    Return nothing if the classes agree or if the check cannot decide.
    """
    design = entered.design
    if not design.has_rounded_terms:
        return None
    error = _EIGENVALUE_ROUNDING * float(np.abs(eigenvalues).max())
    error += entered.screen.coefficient_shift(_surface_columns(design))
    if _classify(eigenvalues, scale=scale, floor=floor, error=error) is not None:
        return None
    if entered.solution is None:
        return None
    rows, _, boundary = entered.solution
    stored = entered.fit.boundary
    represented, *_ = _exact_classes(design, stored, [1] * len(rows.widths), cells, floor)
    found, *recorded = _exact_classes(design, boundary, rows.widths, cells, floor)
    if represented != reported or any(other != found for other in recorded):
        return None
    return None if found == reported else found


def stationary_point(linear: np.ndarray, quadratic: np.ndarray) -> np.ndarray:
    """Return the stationary coordinates of a nonsingular quadratic."""
    return np.linalg.solve(2 * quadratic, -linear)


def canonical_analysis(
    design: EffectsDesign,
    beta: np.ndarray | list[Fraction],
    cells: Sequence[tuple[str, ...]],
    *,
    floor: float,
    entered: EnteredFit | None = None,
) -> EffectsCanonicalAnalysis | None:
    """Classify a quadratic and solve for its stationary point at each categorical cell.

    Pass the fit that supplied the coefficients to compare the class with its entered levels.
    """
    numeric = tuple(design.codes)
    if len(numeric) < 2:
        return None
    quadratic, slopes = quadratic_coefficients(design, beta, cells)
    eigenvalues = np.linalg.eigvalsh(quadratic)
    scale = float(curvature_scale(quadratic, slopes))
    classification = _classify(eigenvalues, scale=scale, floor=floor)
    assert classification is not None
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
        classification=classification,
        entered_classification=None
        if entered is None
        else _entered_class(entered, cells, classification, eigenvalues, scale=scale, floor=floor),
        eigenvalues=eigenvalues.tolist(),
        surfaces=surfaces,
    )
