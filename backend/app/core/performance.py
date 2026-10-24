"""Opt-in performance timing and process-memory instrumentation."""

from __future__ import annotations

import json
import logging
import math
import os
import resource
import sys
import time
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Self

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.env import env_bool

logger = logging.getLogger(__name__)

PERFORMANCE_TIMING_ENV = "PERFORMANCE_TIMING_ENABLED"
_tracker: ContextVar[PerformanceTracker | None] = ContextVar(
    "performance_tracker",
    default=None,
)


@dataclass
class PhaseResult:
    """Aggregate repeated measurements for one named endpoint phase."""

    duration_ms: float = 0.0
    calls: int = 0
    metrics: dict[str, float | int] = field(default_factory=dict)

    def add(self, duration_ms: float, metrics: Mapping[str, float | int]) -> None:
        """Accumulate a phase duration and numeric counters."""
        self.duration_ms += duration_ms
        self.calls += 1
        for name, value in metrics.items():
            self.metrics[name] = self.metrics.get(name, 0) + value

    def as_dict(self) -> dict[str, object]:
        """Return a stable, JSON-serializable phase record."""
        return {
            "duration_ms": round(self.duration_ms, 3),
            "calls": self.calls,
            **self.metrics,
        }


@dataclass
class PerformanceTracker:
    """Collect sanitized named phases for one request."""

    phases: dict[str, PhaseResult] = field(default_factory=dict)

    def record(
        self,
        name: str,
        duration_ms: float,
        metrics: Mapping[str, float | int],
    ) -> None:
        """Record one phase without accepting identifiers or arbitrary values."""
        if not name.replace("_", "").isalnum():
            raise ValueError("performance phase names must be alphanumeric with underscores")
        cleaned: dict[str, float | int] = {}
        for key, value in metrics.items():
            if not key.replace("_", "").isalnum():
                raise ValueError("performance metric names must be alphanumeric with underscores")
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise TypeError("performance phase metrics must be numeric")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("performance phase metrics must be finite")
            cleaned[key] = value
        self.phases.setdefault(name, PhaseResult()).add(duration_ms, cleaned)

    @property
    def measured_ms(self) -> float:
        """Return time assigned to named endpoint phases."""
        return sum(phase.duration_ms for phase in self.phases.values())

    def as_dict(self) -> dict[str, object]:
        """Return named phase records in insertion order."""
        return {name: phase.as_dict() for name, phase in self.phases.items()}


@dataclass
class PhaseTimer:
    """Mutable phase timer that accepts only numeric annotations."""

    name: str
    tracker: PerformanceTracker | None
    started: float = field(default_factory=time.perf_counter)
    metrics: dict[str, float | int] = field(default_factory=dict)

    def annotate(self, **metrics: float | int) -> None:
        """Attach aggregate numeric counters to this phase."""
        if any(
            isinstance(value, bool) or not isinstance(value, int | float)
            for value in metrics.values()
        ):
            raise TypeError("performance phase metrics must be numeric")
        self.metrics.update(metrics)

    def finish(self) -> None:
        """Record the elapsed phase once when timing is enabled."""
        if self.tracker is None:
            return
        elapsed_ms = (time.perf_counter() - self.started) * 1000
        self.tracker.record(self.name, elapsed_ms, self.metrics)
        self.tracker = None

    def __enter__(self) -> Self:
        """Return this timer for context-manager annotations."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Finish the timer whether the measured block succeeds or fails."""
        self.finish()


class _NoOpPhase:
    """Shared immutable phase used while instrumentation is disabled."""

    __slots__ = ()

    def annotate(self, **_metrics: object) -> None:
        """Ignore annotations without validating or retaining them."""

    def finish(self) -> None:
        """Leave the disabled phase inert."""

    def __enter__(self) -> Self:
        """Return the shared disabled phase."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Leave the disabled phase inert when its context exits."""


_NO_OP_PHASE = _NoOpPhase()


def performance_timing_enabled() -> bool:
    """Return whether request performance logging is explicitly enabled."""
    return env_bool(
        PERFORMANCE_TIMING_ENV, default=False, minimum=None, blank="strip",
        true_values={"1", "true", "yes", "on"},
    )


def performance_phase(name: str) -> PhaseTimer | _NoOpPhase:
    """Create a named timer bound to the current request, if any."""
    tracker = _tracker.get()
    if tracker is None:
        return _NO_OP_PHASE
    return PhaseTimer(name=name, tracker=tracker)


class PerformanceTimingMiddleware:
    """Log sanitized ASGI and named endpoint timings when explicitly enabled."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Measure one HTTP request without retaining request-specific values."""
        if scope["type"] != "http" or not performance_timing_enabled():
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        response_started_at: float | None = None
        status_code: int | None = None
        response_bytes = 0
        body_send_seconds = 0.0
        tracker = PerformanceTracker()
        token = _tracker.set(tracker)
        application_failed = False

        async def timed_send(message: Message) -> None:
            nonlocal response_started_at, status_code, response_bytes, body_send_seconds
            message_type = message["type"]
            if message_type == "http.response.start":
                response_started_at = time.perf_counter()
                status_code = int(message["status"])
            if message_type == "http.response.body":
                response_bytes += len(message.get("body", b""))
                send_started = time.perf_counter()
                await send(message)
                body_send_seconds += time.perf_counter() - send_started
                return
            await send(message)

        try:
            await self.app(scope, receive, timed_send)
        except BaseException:
            application_failed = True
            raise
        finally:
            completed = time.perf_counter()
            _tracker.reset(token)
            response_started = response_started_at is not None
            time_to_response_start_ms = (
                (response_started_at - started) * 1000
                if response_started_at is not None
                else None
            )
            report = {
                "event": "http_performance",
                "method": scope.get("method", ""),
                "route": _route_template(scope),
                "response_started": response_started,
                "status_code": status_code,
                "response_bytes": response_bytes if response_started else None,
                "time_to_response_start_ms": (
                    round(time_to_response_start_ms, 3)
                    if time_to_response_start_ms is not None
                    else None
                ),
                "asgi_body_send_ms": (
                    round(body_send_seconds * 1000, 3) if response_started else None
                ),
                "total_asgi_ms": round((completed - started) * 1000, 3),
                "framework_encoding_residual_ms": (
                    round(max(0.0, time_to_response_start_ms - tracker.measured_ms), 3)
                    if time_to_response_start_ms is not None
                    else None
                ),
                "endpoint_phases": tracker.as_dict(),
            }
            try:
                logger.info(
                    json.dumps(report, separators=(",", ":"), sort_keys=True),
                    extra={"performance": report},
                )
            except BaseException:
                if not application_failed:
                    raise


def _route_template(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "<unmatched>"


def process_memory_bytes(
    *,
    platform: str | None = None,
    proc_statm_path: Path = Path("/proc/self/statm"),
) -> dict[str, int | str | None]:
    """Return current RSS where available and platform-correct RSS high-water."""
    resolved_platform = platform or sys.platform
    current_rss: int | None = None
    current_source = "unavailable"
    if resolved_platform.startswith("linux"):
        try:
            fields = proc_statm_path.read_text().split()
            current_rss = int(fields[1]) * os.sysconf("SC_PAGE_SIZE")
            current_source = "proc_self_statm_pages"
        except (IndexError, OSError, ValueError):
            current_rss = None

    raw_high_water = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if resolved_platform == "darwin":
        high_water = int(raw_high_water)
        high_water_source = "getrusage_bytes"
    else:
        high_water = int(raw_high_water * 1024)
        high_water_source = "getrusage_kib"
    return {
        "process_rss_bytes": current_rss,
        "process_rss_source": current_source,
        "process_rss_high_water_bytes": high_water,
        "process_rss_high_water_source": high_water_source,
    }
