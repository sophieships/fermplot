"""Configure the backend log formats and attach the current HTTP request ID."""

import logging
from contextvars import ContextVar

from uvicorn.config import LOGGING_CONFIG
from uvicorn.logging import AccessFormatter, DefaultFormatter

request_id_context = ContextVar("request_id", default="")
_REQUEST_FIELD = " request_id=%(request_id)s"


def _add_request_id(record: logging.LogRecord) -> bool:
    record.request_id = request_id_context.get()
    return True


def configure_logging(level: int | str = logging.INFO) -> None:
    """Format backend logs, including Uvicorn's non-propagating loggers."""
    logging.basicConfig(level=level)
    uvicorn_formats = LOGGING_CONFIG["formatters"]
    for name, formatter in {
        "": logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s" + _REQUEST_FIELD),
        "uvicorn": DefaultFormatter(uvicorn_formats["default"]["fmt"] + _REQUEST_FIELD),
        "uvicorn.access": AccessFormatter(uvicorn_formats["access"]["fmt"] + _REQUEST_FIELD),
    }.items():
        for handler in logging.getLogger(name).handlers:
            handler.addFilter(_add_request_id)
            handler.setFormatter(formatter)
