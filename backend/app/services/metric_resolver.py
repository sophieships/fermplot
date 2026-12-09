"""Metric resolver service for mapping CSV column names to canonical metrics."""

import re
from dataclasses import dataclass, field
from typing import Optional

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from app.core.gas_references import excluded_quantity_kinds
from app.core.quantity_kinds import CUMULATIVE_KINDS
from app.models.domain import MeasurementType

TRAILING_HEADER_UNIT = re.compile(r"\s*(?:\([^)]*\)|\[[^\]]*\])\s*$")


@dataclass
class ResolveResult:
    """Result of resolving a column name; ``metric`` is None when unresolved or ambiguous."""

    metric: Optional[MeasurementType] = None
    confidence: float = 0.0
    candidates: list[tuple[MeasurementType, float]] = field(default_factory=list)


class MetricResolver:
    """Resolve CSV column names to MeasurementType metrics by exact match, then rapidfuzz."""

    FUZZY_THRESHOLD = 90

    def __init__(self, db: Session) -> None:
        self._db = db
        self._metrics: list[MeasurementType] = []
        self._exact_cache: dict[str, list[MeasurementType]] = {}
        self._load()

    def _load(self) -> None:
        """Load active metrics and build exact match cache."""
        self._metrics = (
            self._db.query(MeasurementType).filter(MeasurementType.is_active.is_(True)).all()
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
        """Remove a parenthesised or bracketed unit suffix and normalize for matching."""
        normalized = TRAILING_HEADER_UNIT.sub("", column_name)
        return normalized.strip().lower()

    def _get_best_fuzzy_score(self, normalized: str, metric: MeasurementType) -> float | None:
        """Score a metric's code, name and alternatives when it allows fuzzy matching."""
        if metric.quantity_kind in CUMULATIVE_KINDS:
            return None
        targets = [metric.code, metric.name] + (metric.alternative_names or [])
        return max(fuzz.ratio(normalized, t.lower()) for t in targets)

    def resolve(self, column_name: str) -> ResolveResult:
        """Resolve a single CSV column header to a metric."""
        normalized = self._normalize(column_name)
        excluded = excluded_quantity_kinds(column_name)

        exact_matches = sorted(
            (
                metric
                for metric in self._exact_cache.get(normalized, [])
                if metric.quantity_kind not in excluded
            ),
            key=lambda metric: metric.code,
        )
        if exact_matches:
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
            if metric.quantity_kind not in excluded
            and (score := self._get_best_fuzzy_score(normalized, metric)) is not None
            and score >= self.FUZZY_THRESHOLD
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

        return ResolveResult(confidence=candidates[0][1], candidates=candidates)

    def ranked(self, column_name: str, limit: int) -> list[tuple[MeasurementType, float]]:
        """Return the metrics a column header most resembles, best first, below threshold too.

        A metric ``resolve`` matches exactly scores 100. Eligible fuzzy candidates use
        the same scores as ``resolve``.
        """
        normalized = self._normalize(column_name)
        excluded = excluded_quantity_kinds(column_name)
        exact = {metric.code for metric in self._exact_cache.get(normalized, [])}
        scored = []
        for metric in self._metrics:
            if metric.quantity_kind in excluded:
                continue
            score = (
                100.0 if metric.code in exact else self._get_best_fuzzy_score(normalized, metric)
            )
            if score is not None:
                scored.append((metric, score))
        scored.sort(key=lambda candidate: (-candidate[1], candidate[0].code))
        return scored[:limit]
