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
        self._exact_cache: dict[str, list[MeasurementType]] = {}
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
            self._cache_exact_term(metric.code, metric)
            self._cache_exact_term(metric.name, metric)
            for alt_name in metric.alternative_names or []:
                self._cache_exact_term(alt_name, metric)

    def _cache_exact_term(self, term: str, metric: MeasurementType) -> None:
        """Store normalized exact-match terms without discarding collisions."""
        normalized = self._normalize(term)
        if not normalized:
            return

        matches = self._exact_cache.setdefault(normalized, [])
        if any(existing.code == metric.code for existing in matches):
            return
        matches.append(metric)

    def _normalize(self, column_name: str) -> str:
        """Remove unit suffix in parentheses and normalize for matching."""
        normalized = re.sub(r"\s*\([^)]*\)\s*$", "", column_name)
        return normalized.strip().lower()

    def _get_best_fuzzy_score(self, normalized: str, metric: MeasurementType) -> float:
        """Get highest fuzzy match score across metric's code, name, and alternatives."""
        targets = [metric.code, metric.name] + (metric.alternative_names or [])
        return max(fuzz.ratio(normalized, t.lower()) for t in targets)

    def resolve(self, column_name: str) -> ResolveResult:
        """Resolve a single column name to a metric.

        Args:
            column_name: CSV column header to resolve.

        Returns:
            ResolveResult with metric (if unique match), confidence, and candidates.
        """
        normalized = self._normalize(column_name)

        if normalized in self._exact_cache:
            exact_matches = sorted(
                self._exact_cache[normalized],
                key=lambda metric: metric.code,
            )
            candidates = [(metric, 100.0) for metric in exact_matches]
            if len(exact_matches) == 1:
                return ResolveResult(
                    metric=exact_matches[0],
                    confidence=100.0,
                    candidates=candidates,
                )
            return ResolveResult(
                confidence=100.0,
                candidates=candidates,
            )

        candidates = [
            (metric, score)
            for metric in self._metrics
            if (score := self._get_best_fuzzy_score(normalized, metric))
            >= self.FUZZY_THRESHOLD
        ]
        candidates.sort(key=lambda candidate: (-candidate[1], candidate[0].code))

        if not candidates:
            return ResolveResult()

        if len(candidates) == 1:
            return ResolveResult(
                metric=candidates[0][0],
                confidence=candidates[0][1],
                candidates=candidates,
            )

        # Ambiguous: multiple candidates above threshold
        return ResolveResult(confidence=candidates[0][1], candidates=candidates)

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
