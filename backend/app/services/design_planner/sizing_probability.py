"""Conditional probabilities for a single fixed-design contrast."""

from math import erf, exp, gamma, isfinite, sqrt

import numpy as np
from scipy.integrate import quad
from scipy.special import chdtr, chdtri, stdtrit

from app.schemas.design_sizing import EquivalenceGoal, NoiseScenario, SizingRequest
from app.services.design_planner.metrics import detection_power


def scenarios(request: SizingRequest) -> list[NoiseScenario]:
    """Include the pilot estimate and its one-sided upper confidence limit for σ."""
    result = [NoiseScenario(source="declared", sd=sd) for sd in request.noise]
    if pilot := request.pilot:
        upper = pilot.sd * sqrt(pilot.df / chdtri(pilot.df, pilot.confidence))
        result.append(NoiseScenario(source="pilot", sd=pilot.sd))
        result.append(NoiseScenario(source="pilot_upper", sd=upper))
    return result


def _equivalence(goal: EquivalenceGoal, df: int, se: float) -> float | None:
    """Average the conditional TOST pass probability over the residual chi distribution."""
    critical = float(stdtrit(df, 0.95)) / sqrt(df)
    # Subtract in response units first to preserve a small gap next to either limit.
    left = (goal.margin + goal.true_difference) / se
    right = (goal.margin - goal.true_difference) / se
    normalizer = 2 ** (1 - df / 2) / gamma(df / 2)

    def density(r: float) -> float:
        width = critical * r
        mass = (erf((left - width) / sqrt(2)) + erf((right - width) / sqrt(2))) / 2
        return mass * normalizer * r ** (df - 1) * exp(-r * r / 2)

    # Keep the integration interval near the density even for very large margins.
    end = min(goal.margin / se / critical, sqrt(chdtri(df, 1e-15)))
    result = quad(density, 0, end, epsabs=1e-12, epsrel=1e-12, full_output=1)
    if len(result) != 3 or not isfinite(result[0]):
        return None
    return min(1.0, max(0.0, result[0]))


def probabilities(request: SizingRequest, df: int, errors: list[float]) -> list[float | None]:
    """Evaluate the requested event across SDs using a future variance estimate."""
    goal = request.goal
    if goal.kind == "equivalence":
        return [_equivalence(goal, df, se) for se in errors]
    if goal.kind == "detection":
        values = detection_power(df, goal.change / np.asarray(errors))
    else:
        ratios = goal.half_width / np.asarray(errors) / stdtrit(df, 0.975)
        with np.errstate(over="ignore"):
            values = chdtr(df, df * ratios * ratios)
    return [float(value) if 0 <= value <= 1 else None for value in values]
