"""Configure the backend log formats and attach the current HTTP request ID."""

import json
import logging
import os
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from logging.config import dictConfig
from pathlib import Path

_json_encoder = json.JSONEncoder(separators=(",", ":"))
_EXCEPTION_REQUEST_ID = "_fermplot_request_id"


@dataclass(slots=True)
class RequestLogContext:
    """Hold a request ID shared by copies of the current context."""

    request_id: str


request_id_context = ContextVar[RequestLogContext | None]("request_id", default=None)


def current_request_id() -> str:
    """Return the active request ID or an empty string."""
    context = request_id_context.get()
    return context.request_id if context is not None else ""


def attach_exception_request_id(exception: BaseException) -> None:
    """Keep the request ID for the server's traceback after the request context ends."""
    vars(exception)[_EXCEPTION_REQUEST_ID] = current_request_id()


@dataclass(frozen=True, slots=True)
class RequestLogFields:
    """The HTTP metadata included in a request line."""

    method: str
    path: str
    status: int
    duration_ms: float


class RequestIdFilter(logging.Filter):
    """Attach the active request ID before a handler formats a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Set the request ID or an empty value and keep the record."""
        request_id = current_request_id()
        if not request_id and isinstance(record.exc_info, tuple):
            request_id = getattr(record.exc_info[1], _EXCEPTION_REQUEST_ID, "")
        record.request_id = request_id
        return True


class JsonFormatter(logging.Formatter):
    """Render each record on one line with the server log fields."""

    def format(self, record: logging.LogRecord) -> str:
        """Render the message, HTTP metadata, and any exception traceback."""
        fields: dict[str, str | int | float] = {
            "level": record.levelname,
            "logger": record.name,
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "message": record.getMessage(),
            "request_id": vars(record)["request_id"],
        }
        request = getattr(record, "http_request", None)
        if isinstance(request, RequestLogFields):
            fields.update(
                method=request.method,
                path=request.path,
                status=request.status,
                duration_ms=request.duration_ms,
            )
        if isinstance(record.exc_info, tuple):
            fields["traceback"] = self.formatException(record.exc_info)
        return _json_encoder.encode(fields)


def json_logging_enabled() -> bool:
    """Return whether the process writes JSON log lines."""
    return os.getenv("LOG_FORMAT") == "json"


def configured_formatter(
    fmt: str, text_formatter: Callable[..., logging.Formatter] = logging.Formatter
) -> logging.Formatter:
    """Select the JSON formatter or the configured text formatter."""
    return JsonFormatter() if json_logging_enabled() else text_formatter(fmt)


def configure_logging(level: str) -> None:
    """Use the server's log format in the worker with its configured level."""
    dictConfig(json.loads(Path(__file__).with_name("logging.json").read_text(encoding="utf-8")))
    logging.getLogger().setLevel(level)
