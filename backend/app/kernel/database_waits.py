"""Recognize a database wait that ran out of its allowance."""

_TIMEOUT_SQLSTATES = frozenset({"55P03", "57014"})


def is_bounded_wait_error(exc: BaseException) -> bool:
    """Return whether a database error is a lock or statement timeout."""
    origin = getattr(exc, "orig", exc)
    return getattr(origin, "sqlstate", None) in _TIMEOUT_SQLSTATES
