"""Recognize a database wait that ran out of its allowance."""

_TIMEOUT_SQLSTATES = frozenset({"55P03", "57014"})


def _sqlstate(exc: BaseException) -> str | None:
    return getattr(getattr(exc, "orig", exc), "sqlstate", None)


def is_bounded_wait_error(exc: BaseException) -> bool:
    """Return whether a database error is a lock or statement timeout."""
    return _sqlstate(exc) in _TIMEOUT_SQLSTATES

