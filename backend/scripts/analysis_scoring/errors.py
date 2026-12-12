import math


def relative_error(value: float, truth: float | None) -> float:
    """Return ``|value − truth| / |truth|``.

    Raises:
        ValueError: the truth is missing, zero or not finite.
    """
    if truth is None or truth == 0 or not math.isfinite(truth):
        raise ValueError(f"truth {truth!r} cannot scale a relative error")
    return abs(value - truth) / abs(truth)
