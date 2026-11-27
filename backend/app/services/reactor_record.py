"""The inputs of a reactor balance: time series in canonical units (g, L, h) and one run's record.

``reactor_balance`` reads them (``docs/contracts/reactor-balance.md``, "Inputs").
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise


def require_number(value: object, name: str) -> None:
    """Raise ``ValueError`` unless the value is an int or a float, never a bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, not {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class Series:
    """One channel's finite readings on its own clock, times in hours and never decreasing.

    A repeated time is accepted here and refused by the call that reads it.
    """

    times_hours: Sequence[float]
    values: Sequence[float]

    def __post_init__(self) -> None:
        """Store tuples; reject non-numbers, non-finite numbers, unequal lengths and disorder."""
        times, values = tuple(self.times_hours), tuple(self.values)
        if len(times) != len(values):
            raise ValueError("a series has one value per time")
        for number in (*times, *values):
            require_number(number, "a series reading")
            if not math.isfinite(number):
                raise ValueError("a series reading must be finite")
        if any(b < a for a, b in pairwise(times)):
            raise ValueError("series times must not decrease")
        object.__setattr__(self, "times_hours", times)
        object.__setattr__(self, "values", values)


@dataclass(frozen=True, slots=True)
class ReactorRecord:
    """Everything one run contributes to a balance, keyed by the caller's species identity.

    ``volume_l`` is the measured working volume and ``sampled_volume_l`` the cumulative
    broth withdrawn by sampling. ``delivered_g`` holds cumulative mass delivered per species;
    a species without one received nothing.
    """

    volume_l: Series | None
    concentrations_g_per_l: Mapping[str, Series]
    sampled_volume_l: Series | None = None
    delivered_g: Mapping[str, Series] = field(default_factory=dict)
