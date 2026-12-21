"""Paired synthetic regression cases for prediction after selection."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from typing import Literal

import numpy as np
from scipy.stats import t

from scripts.effects_reference.designs import box_behnken

SEED = 20261219
POINTS = box_behnken()
LOWER, UPPER = -1.5, 2.0
type Bounds = tuple[float, float]
type Observations = tuple[float, float]
type Setting = tuple[Decimal, ...]


def quadratic(a, b, c):
    return [1, a, b, c, a * b, a * c, b * c, a * a, b * b, c * c]


def _noise(stream, shape):
    z, w = np.random.default_rng(stream).standard_normal((2, *shape))
    return z, 0.6 * z + 0.8 * w


def finite_menu(trials: int):
    """Pair a fixed row and the largest fitted primary under two zero means."""
    if trials < 1:
        raise ValueError("The finite menu requires at least one trial")
    matrix = np.array([quadratic(*point) for point in POINTS])
    q, _ = np.linalg.qr(matrix)
    projection = q @ q.T
    df = len(matrix) - q.shape[1]
    train, future = np.random.SeedSequence(SEED).spawn(2)
    values = np.stack(_noise(train, (trials, len(matrix))))
    fitted = values @ projection
    sd = np.linalg.norm(values - fitted, axis=2) / np.sqrt(df)
    winner = fitted[0].argmax(axis=1)
    new = np.stack(_noise(future, (trials,)))
    pointwise = t.isf(0.05, df)
    two_sided = t.isf(0.025, df)
    family = t.isf(0.05 / (2 * len(np.unique(POINTS, axis=0))), df)

    def coverage(choice):
        estimates = fitted[:, np.arange(trials), choice]
        errors = sd * np.sqrt(1 + projection[choice, choice])
        primary, secondary = (estimates - new) / errors
        joint = np.maximum(primary, -secondary)
        return {
            "primary_bias": float(estimates[0].mean()),
            "lower": int(np.count_nonzero(primary <= pointwise)),
            "two_sided": int(np.count_nonzero(abs(primary) <= two_sided)),
            "joint": int(np.count_nonzero(joint <= pointwise)),
            "joint_bonferroni": int(np.count_nonzero(joint <= family)),
        }

    return {"trials": trials, "fixed": coverage(0), "selected": coverage(winner)}


def training(index: int):
    """Return paired observations in Box–Behnken order."""
    a, b, _ = POINTS.T
    z, u = _noise(np.random.SeedSequence(SEED, spawn_key=(index, 0)), (len(POINTS),))
    return np.column_stack((z, 0.6 * a + 0.2 * b**2 + u)).tolist()


def confirmation(index: int, setting: Setting, *, cubic: bool = False) -> Observations:
    """Reveal a fresh pair with an optional interaction invisible on all training rows."""
    a, b, c = map(float, setting)
    z, u = _noise(np.random.SeedSequence(SEED, spawn_key=(index, 1)), ())
    return float(z), float(0.6 * a + 0.2 * b**2 + u + (8 * a * b * c if cubic else 0))


@dataclass(frozen=True)
class Forecast:
    estimate: float
    one_sided: Bounds
    interval: Bounds


@dataclass(frozen=True)
class Choice:
    """Full-precision setting and one-unit predictions on the supported region."""

    setting: Setting
    primary: Forecast
    secondary: Forecast

    @property
    def accepted(self) -> bool:
        return self.primary.one_sided[0] > LOWER and self.secondary.one_sided[1] < UPPER


def score(
    choice: Choice | Literal["no_current_values", "no_feasible_setting"],
    observed: Observations | None = None,
) -> dict[str, bool | None]:
    """Score one start, leaving conditional events undefined outside their populations."""
    selected = isinstance(choice, Choice)
    accepted = selected and choice.accepted
    one_sided = two_sided = met = None
    if selected:
        if observed is None or not all(map(isfinite, observed)):
            raise ValueError("A selected setting requires two finite confirmation values")
        a, b = observed
        first, second = choice.primary, choice.secondary
        met = a >= LOWER and b <= UPPER
        one_sided = first.one_sided[0] <= a and b <= second.one_sided[1]
        two_sided = first.interval[0] <= a <= first.interval[1] and (
            second.interval[0] <= b <= second.interval[1]
        )
    elif observed is not None:
        raise ValueError("A start without a setting cannot have a confirmation")
    elif choice not in ("no_current_values", "no_feasible_setting"):
        raise ValueError(f"Unrecognized selection outcome: {choice!r}")
    false_acceptance = accepted and met is False
    return {
        "withheld": choice == "no_current_values",
        "unresolved": choice == "no_feasible_setting",
        "selected": selected,
        "accepted": accepted,
        "false_acceptance": false_acceptance,
        "failure_given_acceptance": false_acceptance if accepted else None,
        "joint_one_sided": one_sided,
        "joint_two_sided": two_sided,
        "all_limits_met": met,
    }
