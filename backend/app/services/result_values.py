"""Value identity for retained scalar results."""

from app.schemas.retained_balance_results import RetainedBalanceResult, RetainedResponseResult


def _ends(result: RetainedResponseResult) -> tuple[float | None, float | None] | None:
    if isinstance(result, RetainedBalanceResult) and result.bounds is not None:
        return result.bounds.lower, result.bounds.upper
    return None


def same_value(before: RetainedResponseResult, after: RetainedResponseResult) -> bool:
    """Compare outcome, reason and exact scalar independently of other retained evidence."""
    return (before.outcome, before.reason, before.value, _ends(before)) == (
        after.outcome,
        after.reason,
        after.value,
        _ends(after),
    )
