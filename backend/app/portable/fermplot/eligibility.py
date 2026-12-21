"""The same descriptive denominator for prepared studies and their offline exports."""

from typing import Literal

CohortExclusion = Literal["reference", "archived", "unplanned", "blank", "unclassified"]
NoValue = Literal["missing", "incompatible", "ambiguous", "bounded"]
ExclusionReason = Literal[
    CohortExclusion, "stale", "uncomputed", "unavailable", "method_not_runnable", NoValue
]


def cohort_reason(
    *, reference: bool, archived: bool, sample_role: str | None
) -> CohortExclusion | None:
    if reference:
        return "reference"
    if archived:
        return "archived"
    if sample_role is None:
        return "unplanned"
    if sample_role in ("blank", "unclassified"):
        return sample_role
    return None


def summary_reason(
    cohort: CohortExclusion | None,
    unavailable_reason: str | None,
    freshness: Literal["current", "stale", "uncomputed", "unavailable"],
    outcome: Literal["value", NoValue] | None,
) -> ExclusionReason | None:
    """Count a run once, in cohort-before-outcome order."""
    if cohort is not None:
        return cohort
    if unavailable_reason == "method_not_runnable":
        return "method_not_runnable"
    if freshness != "current":
        return freshness
    if outcome is None:
        return "unavailable"
    return None if outcome == "value" else outcome
