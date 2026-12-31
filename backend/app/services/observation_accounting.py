"""Observation counts shared by scalar and balance reductions."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ObservationAccounting:
    """Where every consumed observation went; each lands in exactly one bucket.

    Buckets are assigned in field order: quality first, then an absent value, then time
    and window, then finiteness. ``untimed`` holds observations without a native time
    that a time-bounded window could not place, or that ``last:v1`` needed a time for.
    """

    quality_excluded: int = 0
    missing_value: int = 0
    untimed: int = 0
    outside_window: int = 0
    non_finite: int = 0
    included: int = 0

    @property
    def total(self) -> int:
        """Number of observations consumed."""
        return (
            self.quality_excluded
            + self.missing_value
            + self.untimed
            + self.outside_window
            + self.non_finite
            + self.included
        )


@dataclass(frozen=True, slots=True)
class RateObservationAccounting(ObservationAccounting):
    """Rate accounting additionally separates nonpositive log observations."""

    nonpositive: int = 0

    @property
    def total(self) -> int:
        """Number of consumed observations, including nonpositive log exclusions."""
        return super(RateObservationAccounting, self).total + self.nonpositive
