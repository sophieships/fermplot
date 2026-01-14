"""Metric resolver service for mapping CSV column names to canonical metrics."""

import re
from dataclasses import dataclass, field
from typing import Optional

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from app.models.domain import MeasurementType


@dataclass
class ResolveResult:
    """Result of resolving a column name to a canonical metric.

    Attributes:
        metric: Matched metric, or None if unresolved or ambiguous.
        confidence: Match confidence score (0-100).
        candidates: All matches above threshold, sorted by score descending.
    """

    metric: Optional[MeasurementType] = None
    confidence: float = 0.0
    candidates: list[tuple[MeasurementType, float]] = field(default_factory=list)


class MetricResolver:
    """Resolves CSV column names to canonical MeasurementType metrics.

    Uses exact matching on code, name, and alternative_names first,
    then falls back to fuzzy matching with rapidfuzz.
    """

    FUZZY_THRESHOLD = 90

    def __init__(self, db: Session):
        self._db = db
        self._metrics: list[MeasurementType] = []
        self._exact_cache: dict[str, MeasurementType] = {}
        self._load()

    def _load(self) -> None:
        """Load active metrics and build exact match cache."""
        self._metrics = (
            self._db.query(MeasurementType)
            .filter(MeasurementType.is_active.is_(True))
            .all()
        )

        self._exact_cache = {}
        for metric in self._metrics:
            # Cache code (lowercase)
            self._exact_cache[metric.code.lower()] = metric

            # Cache name (lowercase)
            self._exact_cache[metric.name.lower()] = metric

            # Cache alternative names (lowercase)
            if metric.alternative_names:
                for alt_name in metric.alternative_names:
                    self._exact_cache[alt_name.lower()] = metric

    def _normalize(self, column_name: str) -> str:
        """Remove unit suffix in parentheses and normalize for matching."""
        # Remove unit in parentheses: "Temperature (°C)" -> "Temperature"
        normalized = re.sub(r"\s*\([^)]*\)\s*$", "", column_name)
        return normalized.strip().lower()

    def resolve(self, column_name: str) -> ResolveResult:
        """Resolve a single column name to a metric.

        Args:
            column_name: CSV column header to resolve.

        Returns:
            ResolveResult with metric (if unique match), confidence, and candidates.
        """
        normalized = self._normalize(column_name)

        # Try exact match first
        if normalized in self._exact_cache:
            metric = self._exact_cache[normalized]
            return ResolveResult(
                metric=metric,
                confidence=100.0,
                candidates=[(metric, 100.0)],
            )

        # Fuzzy match against all metrics
        candidates: list[tuple[MeasurementType, float]] = []

        for metric in self._metrics:
            best_score = 0.0

            # Check code
            score = fuzz.ratio(normalized, metric.code.lower())
            best_score = max(best_score, score)

            # Check name
            score = fuzz.ratio(normalized, metric.name.lower())
            best_score = max(best_score, score)

            # Check alternative names
            if metric.alternative_names:
                for alt_name in metric.alternative_names:
                    score = fuzz.ratio(normalized, alt_name.lower())
                    best_score = max(best_score, score)

            if best_score >= self.FUZZY_THRESHOLD:
                candidates.append((metric, best_score))

        # Sort by score descending
        candidates.sort(key=lambda x: x[1], reverse=True)

        if not candidates:
            # No matches above threshold
            return ResolveResult(metric=None, confidence=0.0, candidates=[])

        if len(candidates) == 1:
            # Single match
            metric, score = candidates[0]
            return ResolveResult(metric=metric, confidence=score, candidates=candidates)

        # Ambiguous: multiple candidates above threshold
        return ResolveResult(metric=None, confidence=candidates[0][1], candidates=candidates)

    def resolve_batch(
        self, column_names: list[str]
    ) -> dict[str, ResolveResult]:
        """Resolve multiple column names.

        Args:
            column_names: List of CSV column headers to resolve.

        Returns:
            Dict mapping each column name to its ResolveResult.
        """
        return {name: self.resolve(name) for name in column_names}
