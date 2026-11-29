"""Configure the backend log formats and attach the current HTTP request ID."""

import json
import logging
from contextvars import ContextVar
from dataclasses import dataclass
from logging.config import dictConfig
from pathlib import Path


@dataclass(slots=True)
class RequestLogContext:
    """Hold a request ID shared by copies of the current context."""

    request_id: str


request_id_context = ContextVar[RequestLogContext | None]("request_id", default=None)


class RequestIdFilter(logging.Filter):
    """Attach the active request ID before a handler formats a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Set the request ID or an empty value and keep the record."""
        context = request_id_context.get()
        record.request_id = context.request_id if context is not None else ""
        return True


def configure_logging(level: str) -> None:
    """Use the server's log format in the worker with its configured level."""
    dictConfig(json.loads(Path(__file__).with_name("logging.json").read_text(encoding="utf-8")))
    logging.getLogger().setLevel(level)
