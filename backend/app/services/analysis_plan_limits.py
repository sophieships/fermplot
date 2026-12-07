"""Validate response limit declarations against the experiment's response catalog."""

from collections.abc import Mapping, Sequence
from uuid import UUID

from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.schemas.analysis_plans import AnalysisPlanResponseLimit, EquivalenceResponseOption


def validate_response_limits(
    limits: Sequence[AnalysisPlanResponseLimit], responses: Mapping[UUID, EquivalenceResponseOption]
) -> None:
    """Require one valid limit declaration per active response of the experiment."""
    if {item.response_id for item in limits} - responses.keys():
        raise NotVisible()
    seen = set()
    for item in limits:
        response = responses[item.response_id]
        bounds = [bound for bound in (item.lower, item.upper) if bound is not None]
        if item.response_id in seen:
            reason = "declare limits once per response"
        elif not bounds:
            reason = "enter at least one bound"
        elif item.lower is not None and item.upper is not None and item.lower >= item.upper:
            reason = "the lower bound must be below the upper bound"
        elif response.scale == "log" and min(bounds) <= 0:
            reason = "bounds must be positive for a log-scale response"
        else:
            seen.add(item.response_id)
            continue
        raise Refusal(
            RefusalKind.INVALID,
            "analysis_plan_response_limit_invalid",
            response_id=str(item.response_id),
            message=f"{response.label}: {reason}.",
        )
