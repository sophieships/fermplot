"""The ``metrics`` selector rule shared by run data and comparison."""

from collections.abc import Sequence

from app.kernel.refusals import Refusal, RefusalKind


def normalize_metric_filter(selectors: Sequence[str]) -> list[str]:
    """Return trimmed metric selectors, deduplicated in first-occurrence order.

    Raises:
        Refusal: ``422 invalid_metric_filter`` when an entry is blank or no entry is given.
    """
    normalized: list[str] = []
    for raw_selector in selectors:
        selector = raw_selector.strip()
        if not selector:
            raise Refusal(
                RefusalKind.INVALID,
                "invalid_metric_filter",
                message="metrics entries must not be blank",
            )
        if selector not in normalized:
            normalized.append(selector)
    if not normalized:
        raise Refusal(
            RefusalKind.INVALID,
            "invalid_metric_filter",
            message="metrics must include at least one metric when provided",
        )
    return normalized
