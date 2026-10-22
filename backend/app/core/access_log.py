"""Keep invite and password-reset tokens out of the uvicorn access log."""

import logging
import re

_TOKEN_PARAM = re.compile(r"([?&]token=)[^&\s]*")


class RedactTokenFilter(logging.Filter):
    """Replace the value of a ``token`` query parameter in access-log arguments."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite the record's arguments in place and always keep the record."""
        if isinstance(record.args, tuple):
            record.args = tuple(
                _TOKEN_PARAM.sub(r"\1REDACTED", arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
        return True


def install_access_log_redaction() -> None:
    """Attach the filter to uvicorn's access logger."""
    logging.getLogger("uvicorn.access").addFilter(RedactTokenFilter())
