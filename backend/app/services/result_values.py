"""Value identity for retained scalar results."""

from app.schemas.retained_inputs import RetainedScalarResult


def same_value(before: RetainedScalarResult, after: RetainedScalarResult) -> bool:
    """Compare outcome, reason and exact scalar independently of other retained evidence."""
    return (before.outcome, before.reason, before.value) == (
        after.outcome,
        after.reason,
        after.value,
    )
