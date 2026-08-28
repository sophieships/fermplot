"""Expose the core opt-in performance middleware from the middleware package."""

from app.core.performance import PerformanceTimingMiddleware

__all__ = ["PerformanceTimingMiddleware"]
