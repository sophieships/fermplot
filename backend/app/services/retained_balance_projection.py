"""Freeze balance evaluator evidence for the retained result readers."""

from app.schemas.retained_balance_results import (
    PooledCounts,
    RepeatAdvisory,
    RetainedBalanceResult,
    balance_output_identity,
)
from app.services.scientific_balance_results import BalanceResult
from app.services.scientific_outcomes import ReasonCode
from app.services.solution_strengths import SOLUTION_DELIVERIES_DISJOINT


def retain_balance_result(result: BalanceResult) -> RetainedBalanceResult:
    """Project the evaluator outcome without rounding values or recomputing balances."""
    unit, basis = balance_output_identity(result.method)
    closure = result.closure or result.mass_closure
    reason = result.reason
    if reason is not None and reason != SOLUTION_DELIVERIES_DISJOINT:
        reason = ReasonCode(reason)
    return RetainedBalanceResult.model_validate(
        {
            "schema_version": 2,
            "run_id": result.run_id,
            "method": result.method,
            "implementation_digest": result.implementation_digest,
            "outcome": result.outcome.value,
            "value": result.value,
            "reason": reason,
            "unit": unit,
            "basis": basis,
            "bounds": result.bounds,
            "display_value": result.display_value,
            "volume_source": closure.volume_source if closure is not None else result.volume_source,
            "withdrawal_source": (
                closure.withdrawal_source if closure is not None else result.withdrawal_source
            ),
            "deliveries": dict(result.deliveries),
            "delivered_g": dict(result.mass_closure.delivered_g) if result.mass_closure else {},
            "ignored_delivered_species": result.ignored_delivered_species,
            "pooled": {
                role: PooledCounts(groups=counts.pooled_groups, readings=counts.pooled_readings)
                for role, counts in result.accounting.items()
            },
            "repeat_advisories": {
                role: tuple(
                    RepeatAdvisory(
                        time_hours=item.time_hours,
                        level=item.level,
                        relative_spread=(
                            str(item.relative_spread) if item.relative_spread is not None else None
                        ),
                    )
                    for item in items
                    if not item.withheld
                )
                for role, items in result.repeat_disagreements.items()
            },
            "sample_share_warnings": result.sample_share_warnings,
            "volume_warning": result.volume_warning,
            "fit": result.fit,
            "interval_covers": result.interval_covers,
            "interval_withheld": result.interval_withheld,
            "coverage": closure.coverage if closure is not None else None,
            "missing_terms": closure.missing_terms if closure is not None else (),
        },
        from_attributes=True,
    )
