"""Business logic services for FermPlot."""

from app.services.metric_resolver import MetricResolver, ResolveResult

__all__ = ["MetricResolver", "ResolveResult"]


def __getattr__(name: str):
    """Lazy import to avoid circular dependency with csv_processor."""
    if name == "IngestionPipeline":
        from app.services.ingestion_pipeline import IngestionPipeline

        return IngestionPipeline
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
