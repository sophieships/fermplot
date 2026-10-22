"""Keep invite and password-reset tokens out of the uvicorn access log."""

import logging
from urllib.parse import unquote

_TOKEN_PATHS = frozenset({"/api/auth/invite", "/api/auth/password-reset"})


def _without_token_query(arg: object) -> object:
    if not isinstance(arg, str) or "?" not in arg:
        return arg
    path = arg.split("?", 1)[0]
    if unquote(path).rstrip("/") in _TOKEN_PATHS:
        return path
    return arg


class DropTokenQueryFilter(logging.Filter):
    """Log the invite and reset preview paths without their query string."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite the record's arguments in place and always keep the record."""
        if isinstance(record.args, tuple):
            record.args = tuple(_without_token_query(arg) for arg in record.args)
        return True


def install_access_log_redaction() -> None:
    """Attach the filter to uvicorn's access logger."""
    logging.getLogger("uvicorn.access").addFilter(DropTokenQueryFilter())
