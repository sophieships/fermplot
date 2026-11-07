"""Recognize a database wait that ran out of its allowance."""

_LOCK_TIMEOUT_SQLSTATE = "55P03"
_TIMEOUT_SQLSTATES = frozenset({_LOCK_TIMEOUT_SQLSTATE, "57014"})


def _sqlstate(exc: BaseException) -> str | None:
    return getattr(getattr(exc, "orig", exc), "sqlstate", None)


def is_bounded_wait_error(exc: BaseException) -> bool:
    """Return whether a database error is a lock or statement timeout."""
    return _sqlstate(exc) in _TIMEOUT_SQLSTATES


def is_lock_timeout_error(exc: BaseException) -> bool:
    """Return whether a database error is a lock wait that ran out of its timeout."""
    return _sqlstate(exc) == _LOCK_TIMEOUT_SQLSTATE
