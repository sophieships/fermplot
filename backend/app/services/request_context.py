"""Helpers for propagating request context into service-layer calls."""

from __future__ import annotations

import inspect
import logging
from collections.abc import Callable
from typing import Any, TypeVar

from fastapi import Request

logger = logging.getLogger(__name__)

T = TypeVar("T")


def call_with_optional_request(
    method: Callable[..., T],
    request: Request,
    /,
    **kwargs: Any,
) -> T:
    """Call a method with request context when its signature supports it."""
    if "request" in inspect.signature(method).parameters:
        return method(request=request, **kwargs)

    logger.warning(
        "Skipping request context for %s because its signature has no request parameter",
        getattr(method, "__qualname__", repr(method)),
    )
    return method(**kwargs)
