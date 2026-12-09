"""Search the supported region of fitted quadratic Effects responses."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Literal, TypedDict

import numpy as np
from scipy.optimize import minimize

from app.core.response_objective import ResponseObjective
from app.schemas.analysis_plans import EffectsModel
from app.schemas.study_effects import EffectsNumericCoding
from app.services.effects.fit.canonical import (
    is_ridge,
    quadratic_coefficients,
    stationary_point,
    surface_scale,
)
from app.services.effects.fit.design import EffectsDesign, Level, natural_value
from app.services.effects.fit.ols import EffectsOLS
from app.services.effects.fit.predictions import (
    TOLERANCE,
    FittedRegion,
    SettingPrediction,
    predict_setting,
)

__all__ = ["SettingOptimum", "search_optima", "supports_optimum_search"]

OBJECTIVE_TIE_TOLERANCE = 1e-9
SETTING_TOLERANCE = 1e-6
type ConstraintSlack = Callable[[Mapping[str, str | float]], float]


class SettingOptimum(TypedDict):
    """A supported optimum and its pointwise prediction for one categorical combination."""

    coded: dict[str, str | float]
    natural: dict[str, str | Decimal]
    prediction: SettingPrediction
    label: Literal["Run design point", "Predicted, not run"]
    on_leverage_boundary: bool
    on_box_face: bool


def _pick(
    points: np.ndarray, linear: np.ndarray, quadratic: np.ndarray, sign: int
) -> tuple[float, ...]:
    values = sign * (points * (linear + points @ quadratic)).sum(axis=1)
    best = values.min()
    tied = points[values - best <= OBJECTIVE_TIE_TOLERANCE * max(1, abs(best))]
    for axis in range(points.shape[1]):
        smallest = tied[:, axis].min()
        tied = tied[tied[:, axis] <= smallest + SETTING_TOLERANCE]
    return min(tuple(map(float, point)) for point in tied)


def _search(
    region: FittedRegion,
    fitted: set[tuple[float, ...]],
    leverage: Callable[[Iterable[float]], float],
    linear: np.ndarray,
    quadratic: np.ndarray,
    sign: int,
    *,
    scale: float,
    floor: float,
    constraint: Callable[[Sequence[float]], float] | None,
) -> tuple[float, ...] | None:
    objective_scale = max(np.abs(linear).max(), np.abs(quadratic).max()) or 1.0
    scaled_linear = linear / objective_scale
    scaled_quadratic = quadratic / objective_scale

    def objective(point: np.ndarray) -> float:
        return float(sign * point @ (scaled_linear + scaled_quadratic @ point))

    def gradient(point: np.ndarray) -> np.ndarray:
        return sign * (scaled_linear + 2 * scaled_quadratic @ point)

    def leverage_slack(point: np.ndarray) -> float:
        return region.max_leverage - leverage(point)

    def feasible(point: tuple[float, ...]) -> bool:
        return region.contains(point, leverage(point)) and (
            constraint is None or constraint(point) >= -1e-12
        )

    constraints = [{"type": "ineq", "fun": leverage_slack}]
    if constraint is not None:
        constraints.append({"type": "ineq", "fun": constraint})

    starts = {*fitted, tuple((low + high) / 2 for low, high in region.bounds)}
    curvature = sign * np.linalg.eigvalsh(quadratic)
    stationary = None
    if not is_ridge(curvature, scale=scale, floor=floor):
        point = tuple(map(float, stationary_point(linear, quadratic)))
        if feasible(point):
            stationary = point
        if region.contains(point, leverage(point)):
            starts.add(point)

    candidates = starts.copy()
    for start in sorted(starts):
        result = minimize(
            objective,
            start,
            jac=gradient,
            bounds=region.bounds,
            constraints=constraints,
            method="SLSQP",
            options={"ftol": 1e-14},
        )
        # SLSQP can report a line-search failure at a feasible boundary optimum.
        candidates.add(tuple(map(float, result.x)))
    supported = [point for point in candidates if feasible(point)]
    if stationary is not None and (curvature > 0).all():
        return stationary
    return _pick(np.array(supported), scaled_linear, scaled_quadratic, sign) if supported else None


def supports_optimum_search(
    design: EffectsDesign, model: EffectsModel, objective: ResponseObjective | None
) -> bool:
    """Report whether the fitted model and objective admit a confirmation search."""
    return (
        model == "full_quadratic"
        and objective in (ResponseObjective.MAXIMIZE, ResponseObjective.MINIMIZE)
        and bool(design.codes)
    )


def search_optima(
    design: EffectsDesign,
    fit: EffectsOLS,
    fitted_settings: Sequence[tuple[Level, tuple[str, ...]]],
    *,
    model: EffectsModel,
    objective: ResponseObjective | None,
    constraint: ConstraintSlack | None = None,
) -> dict[tuple[str, ...], SettingOptimum]:
    """Search each fitted categorical combination for a supported response optimum.

    Supply only the (block, levels) pairs that contributed to the response fit.
    """
    if not supports_optimum_search(design, model, objective):
        return {}
    sign = -1 if objective is ResponseObjective.MAXIMIZE else 1
    region = FittedRegion(design, fit, fitted_settings)
    categories = tuple(region.points)
    quadratic, slopes = quadratic_coefficients(design, fit.beta, categories)
    scale = surface_scale(design, fit.beta)
    optima = {}
    for category, linear in zip(categories, slopes, strict=True):
        fixed = dict(zip(design.categorical, category, strict=True))

        def leverage(numeric: Iterable[float], fixed: dict[int, str] = fixed) -> float:
            row = design.row(fixed | dict(zip(design.codes, numeric, strict=True)))
            return fit.prediction_leverage(row)

        def coded_setting(
            numeric: Sequence[float], fixed: dict[int, str] = fixed
        ) -> dict[str, str | float]:
            point = fixed | dict(zip(design.codes, map(float, numeric), strict=True))
            return {name: point[i] for i, name in enumerate(design.factors, start=design.offset)}

        best = _search(
            region,
            region.points[category],
            leverage,
            linear,
            quadratic,
            sign,
            scale=scale,
            floor=fit.floor,
            constraint=(lambda numeric: constraint(coded_setting(numeric)))
            if constraint is not None
            else None,
        )
        if best is None:
            continue
        coded = coded_setting(best)
        natural: dict[str, str | Decimal] = {}
        for name, value in coded.items():
            coding = design.coding[name]
            if isinstance(value, str):
                natural[name] = value
            else:
                assert isinstance(coding, EffectsNumericCoding)
                natural[name] = natural_value(coding, value)
        prediction = predict_setting(design, fit, fitted_settings, coded)
        support = prediction["support"]
        optima[category] = SettingOptimum(
            coded=coded,
            natural=natural,
            prediction=prediction,
            label="Run design point" if support["status"] == "tested" else "Predicted, not run",
            on_leverage_boundary=support["leverage"] >= region.max_leverage * (1 - TOLERANCE),
            on_box_face=any(
                min(abs(value - low), abs(value - high)) <= TOLERANCE
                for value, (low, high) in zip(best, region.bounds, strict=True)
            ),
        )
    return optima
