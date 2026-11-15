"""Materialize run-scoped derived metrics from persisted analysis outputs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import chain
import logging
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.core.digests import ASCII_COMPACT, canonical_sequence_digest, signed_lock_key
from app.core.measurement_identity import metric_filter
from app.core.quality import (
    DEFAULT_QUALITY_FILTER,
    normalize_quality_filter,
)
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AuditAction,
    DerivedMetric,
    Measurement,
    Run,
    TargetType,
)
from app.services.analysis_results import METHOD_VERSION, AnalysisService
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import (
    JsonValue,
    derived_metric_materialization_snapshot,
    json_safe,
)


logger = logging.getLogger(__name__)


LINEAGE_HASH_PAGE_SIZE = 5_000

PRIMARY_NUMERIC_KEYS = {
    "growth_rate": "growth_rate",
    "yield": "yield",
    "productivity": "productivity",
}


def value_unit(
    result_type: str,
    selected_variables: Mapping[str, object] | None,
    *,
    analysis_run_id: UUID | None = None,
) -> str | None:
    """Compose a derived metric's display unit from the parent run's selected-variable snapshot.

    Labels only; never converts a value (``docs/contracts/metric-identity.md``).

    Returns:
        ``"1/h"`` for a growth rate; a composed unit for productivity and yield;
        ``None`` when a needed role has no unit or the type has no scalar value.
    """
    context = {"analysis_run_id": str(analysis_run_id) if analysis_run_id else None}
    if result_type == "growth_rate":
        # Slope of ln(biomass) against hours: per-hour whatever the biomass unit is.
        return "1/h"
    if result_type == "productivity":
        product = _role_unit(selected_variables, "product", result_type=result_type, **context)
        return f"{product}/h" if product else None
    if result_type == "yield":
        product = _role_unit(selected_variables, "product", result_type=result_type, **context)
        substrate = _role_unit(selected_variables, "substrate", result_type=result_type, **context)
        if product is None or substrate is None:
            return None
        return f"{product}/{_as_denominator(substrate)}"
    if result_type in PRIMARY_NUMERIC_KEYS:
        logger.warning(
            "No unit rule for scalar result type",
            extra={"result_type": result_type},
        )
    return None


def _role_unit(
    selected_variables: Mapping[str, object] | None,
    role: str,
    *,
    result_type: str,
    analysis_run_id: str | None,
) -> str | None:
    # No warning here: `_SelectedVariablesCache._load` already reported a non-Mapping snapshot.
    if not isinstance(selected_variables, Mapping):
        return None
    context = {"role": role, "result_type": result_type, "analysis_run_id": analysis_run_id}
    if role not in selected_variables:
        logger.warning(
            "Analysis run has no %s variable for a %s metric",
            role,
            result_type,
            extra=context,
        )
        return None
    snapshot = selected_variables.get(role)
    if not isinstance(snapshot, Mapping):
        logger.warning(
            "Selected-variable snapshot for role %s is not an object",
            role,
            extra={**context, "type": type(snapshot).__name__},
        )
        return None
    unit = snapshot.get("unit")
    if not isinstance(unit, str) or not unit.strip():
        return None
    return unit.strip()


class _SelectedVariablesCache:
    """Resolve each metric's parent analysis-run variable snapshot at most once.

    Not re-scoped by workspace: ``fermplot_check_derived_metric_workspace``
    (``alembic/baseline/schema.sql``) already rejects a cross-workspace analysis run.
    """

    def __init__(self, db: Session):
        self._db = db
        self._by_analysis_run_id: dict[UUID, Mapping[str, object] | None] = {}

    def get(self, analysis_run_id: UUID | None) -> Mapping[str, object] | None:
        """Return the selected-variable snapshot for one analysis run, if it has one."""
        if analysis_run_id is None:
            return None
        if analysis_run_id not in self._by_analysis_run_id:
            self._by_analysis_run_id[analysis_run_id] = self._load(analysis_run_id)
        return self._by_analysis_run_id[analysis_run_id]

    def _load(self, analysis_run_id: UUID) -> Mapping[str, object] | None:
        analysis_run = self._db.get(AnalysisRun, analysis_run_id)
        if analysis_run is None:
            logger.warning(
                "Derived metric references a missing analysis run",
                extra={"analysis_run_id": str(analysis_run_id)},
            )
            return None
        snapshot = analysis_run.selected_variables
        if snapshot is None:
            logger.warning(
                "Analysis run recorded no selected_variables snapshot",
                extra={"analysis_run_id": str(analysis_run_id)},
            )
            return None
        if not isinstance(snapshot, Mapping):
            logger.warning(
                "Analysis run selected_variables is not an object",
                extra={
                    "analysis_run_id": str(analysis_run_id),
                    "type": type(snapshot).__name__,
                },
            )
            return None
        return snapshot


def _as_denominator(unit: str) -> str:
    # Unparenthesised g/L/g/L parses as ((g/L)/g)/L; `/`, space and `*` mark a compound unit.
    return f"({unit})" if any(token in unit for token in ("/", " ", "*")) else unit


@dataclass(frozen=True)
class DerivedMetricRead:
    """Latest derived metric plus the freshness, filters and unit resolved at read time."""

    metric: DerivedMetric
    stale: bool
    current_lineage_hash: str
    requested_quality_filter: tuple[str, ...]
    computed_quality_filter: tuple[str, ...] | None
    # No default: a read path that forgets to resolve a unit must fail, not read as unknown.
    unit: str | None


@dataclass(frozen=True)
class DerivedMetricLatest:
    """A run's latest derived metrics under one filter and every filter it has metrics under."""

    metrics: list[DerivedMetricRead]
    current_lineage_hash: str
    computed_quality_filters: list[tuple[str, ...]]


@dataclass(frozen=True)
class DerivedMetricRecompute:
    """Result of recomputing and materializing derived metrics."""

    analysis_run: AnalysisRun
    metrics: list[DerivedMetric]
    current_lineage_hash: str
    requested_quality_filter: tuple[str, ...]


class DerivedMetricService:
    """Read and materialize versioned derived metrics for a run."""

    def __init__(self, analysis_service: AnalysisService | None = None):
        self._analysis_service = analysis_service or AnalysisService()

    def current_lineage_hash(
        self,
        db: Session,
        *,
        run_id: UUID,
        quality_filter: tuple[str, ...] | None = DEFAULT_QUALITY_FILTER,
        workspace_id: UUID | None = None,
    ) -> str:
        """Hash the role metrics and the run's Measurement inputs analysis reads from them."""
        effective_quality_filter = normalize_quality_filter(
            quality_filter,
            default=DEFAULT_QUALITY_FILTER,
        )
        role_metrics = self._analysis_service.metrics_by_role(db)
        metrics = [metric for candidates in role_metrics.values() for metric in candidates]
        query = select(
            Measurement.id,
            Measurement.measurement_type_id,
            Measurement.measurement_type_version,
            Measurement.quality,
            Measurement.time_hours,
            Measurement.value_numeric,
            Measurement.value_text,
            Measurement.value_json,
        ).where(
            Measurement.run_id == run_id,
            metric_filter(
                [str(metric.code) for metric in metrics], [metric.id for metric in metrics]
            ),
        )
        if workspace_id is not None:
            query = query.where(Measurement.workspace_id == workspace_id)
        if effective_quality_filter is not None:
            query = query.where(Measurement.quality.in_(effective_quality_filter))
        rows = db.execute(
            query.order_by(Measurement.id).execution_options(yield_per=LINEAGE_HASH_PAGE_SIZE)
        )
        roles = {
            role: sorted(str(metric.id) for metric in candidates)
            for role, candidates in role_metrics.items()
        }
        return canonical_sequence_digest(
            chain(
                [{"roles": roles}],
                (
                    {
                        "id": str(row.id),
                        "measurement_type_id": str(row.measurement_type_id),
                        "measurement_type_version": row.measurement_type_version,
                        "quality": row.quality,
                        "time_hours": row.time_hours,
                        "value_numeric": row.value_numeric,
                        "value_text": row.value_text,
                        "value_json": json_safe(row.value_json),
                    }
                    for row in rows
                ),
            ),
            ASCII_COMPACT,
        )

    def latest_for_run(
        self,
        db: Session,
        *,
        run_id: UUID,
        quality_filter: tuple[str, ...] | None = DEFAULT_QUALITY_FILTER,
        workspace_id: UUID | None = None,
    ) -> DerivedMetricLatest:
        """Return the latest derived metric per result and variable under the current method.

        Rows an earlier method version computed stay stored and are never returned or
        counted. ``computed_quality_filters`` lists every filter the run has metrics
        under, newest first by each filter's newest row.
        """
        requested_quality_filter = normalize_quality_filter(
            quality_filter,
            default=DEFAULT_QUALITY_FILTER,
        )
        current_hash = self.current_lineage_hash(
            db,
            run_id=run_id,
            quality_filter=requested_quality_filter,
            workspace_id=workspace_id,
        )
        rows: Sequence[DerivedMetric] = (
            db.query(DerivedMetric)
            .options(defer(DerivedMetric.input_measurement_ids))
            .filter(
                DerivedMetric.run_id == run_id,
                DerivedMetric.method_version == METHOD_VERSION.value,
            )
            .order_by(DerivedMetric.version.desc(), DerivedMetric.created_at.desc())
            .all()
        )
        latest: dict[tuple[str, str | None], DerivedMetric] = {}
        newest_by_filter: dict[tuple[str, ...], datetime] = {}
        for row in rows:
            computed_quality_filter = normalize_quality_filter(row.quality_filter)
            if computed_quality_filter is None:
                continue
            newest = newest_by_filter.get(computed_quality_filter)
            if newest is None or row.created_at > newest:
                newest_by_filter[computed_quality_filter] = row.created_at
            if computed_quality_filter != requested_quality_filter:
                continue
            key = (row.result_type, row.variable_code)
            if key not in latest:
                latest[key] = row
        selected_variables = _SelectedVariablesCache(db)
        reads = [
            DerivedMetricRead(
                metric=row,
                stale=row.lineage_hash != current_hash,
                current_lineage_hash=current_hash,
                requested_quality_filter=requested_quality_filter,
                computed_quality_filter=normalize_quality_filter(row.quality_filter),
                unit=value_unit(
                    row.result_type,
                    selected_variables.get(row.analysis_run_id),
                    analysis_run_id=row.analysis_run_id,
                ),
            )
            for row in latest.values()
        ]
        computed_quality_filters = sorted(newest_by_filter, key=",".join)
        computed_quality_filters.sort(key=newest_by_filter.__getitem__, reverse=True)
        return DerivedMetricLatest(
            metrics=reads,
            current_lineage_hash=current_hash,
            computed_quality_filters=computed_quality_filters,
        )

    def recompute_run(
        self,
        db: Session,
        *,
        run_record: Run,
        quality_filter: tuple[str, ...] | None,
        parameters: Mapping[str, JsonValue] | None,
        ctx: AuditContext,
    ) -> DerivedMetricRecompute:
        """Run the existing analysis stack and materialize derived metric versions."""
        requested_quality_filter = normalize_quality_filter(
            quality_filter,
            default=DEFAULT_QUALITY_FILTER,
        )
        execution = self._analysis_service.run_run_analysis(
            db,
            run_record=run_record,
            quality_filter=requested_quality_filter,
            parameters=parameters,
            ctx=ctx,
            commit=False,
        )
        workspace_id = _required_workspace_id(run_record)
        if execution.analysis_run.workspace_id != workspace_id:
            raise ValueError("Analysis run workspace does not match recompute run")
        current_hash = self.current_lineage_hash(
            db,
            run_id=run_record.id,
            quality_filter=tuple(execution.analysis_run.quality_filter or DEFAULT_QUALITY_FILTER),
            workspace_id=workspace_id,
        )
        metrics = self.materialize_analysis_run(
            db,
            analysis_run=execution.analysis_run,
            lineage_hash=current_hash,
            commit=False,
        )
        snapshot = derived_metric_materialization_snapshot(
            metrics,
            run_id=run_record.id,
            analysis_run_id=execution.analysis_run.id,
            method_version=execution.analysis_run.method_version,
            quality_filter=requested_quality_filter,
            lineage_hash=current_hash,
        )
        log_event(
            db,
            ctx=ctx,
            action=AuditAction.CREATE,
            target_type=TargetType.DERIVED_METRIC,
            target_id=str(execution.analysis_run.id),
            after=snapshot,
            workspace_id=workspace_id,
        )
        db.commit()
        return DerivedMetricRecompute(
            analysis_run=execution.analysis_run,
            metrics=metrics,
            current_lineage_hash=current_hash,
            requested_quality_filter=requested_quality_filter,
        )

    def materialize_analysis_run(
        self,
        db: Session,
        *,
        analysis_run: AnalysisRun,
        lineage_hash: str,
        commit: bool = True,
    ) -> list[DerivedMetric]:
        """Append DerivedMetric rows for each persisted analysis result."""
        if analysis_run.run_id is None:
            return []
        if not commit:
            return self._materialize_with_savepoints(
                db,
                analysis_run=analysis_run,
                lineage_hash=lineage_hash,
            )
        max_attempts = 2
        for attempt in range(1, max_attempts + 1):
            try:
                metrics = self._stage_derived_metrics(
                    db,
                    analysis_run=analysis_run,
                    lineage_hash=lineage_hash,
                )
                db.flush()
                if commit:
                    db.commit()
                if attempt > 1:
                    logger.info(
                        "Recovered derived-metric version collision on retry",
                        extra={
                            "run_id": str(analysis_run.run_id),
                            "analysis_run_id": str(analysis_run.id),
                            "attempt": attempt,
                        },
                    )
                return metrics
            except IntegrityError:
                if not hasattr(db, "rollback"):
                    raise TypeError(
                        f"materialize_analysis_run requires a Session-like db with "
                        f"rollback(); got {type(db).__name__}"
                    ) from None
                db.rollback()
                if attempt == max_attempts:
                    raise
        raise AssertionError("materialize_analysis_run retry loop exited without result")

    def _materialize_with_savepoints(
        self,
        db: Session,
        *,
        analysis_run: AnalysisRun,
        lineage_hash: str,
    ) -> list[DerivedMetric]:
        """Retry collisions without rolling back the staged analysis transaction."""
        begin_nested = getattr(db, "begin_nested", None)
        if not callable(begin_nested):
            raise TypeError(
                "commit=False materialization requires a Session-like db with "
                f"begin_nested(); got {type(db).__name__}"
            )
        max_attempts = 2
        for attempt in range(1, max_attempts + 1):
            try:
                with begin_nested():
                    metrics = self._stage_derived_metrics(
                        db,
                        analysis_run=analysis_run,
                        lineage_hash=lineage_hash,
                    )
                    db.flush()
                if attempt > 1:
                    logger.info(
                        "Recovered derived-metric version collision on retry",
                        extra={
                            "run_id": str(analysis_run.run_id),
                            "analysis_run_id": str(analysis_run.id),
                            "attempt": attempt,
                        },
                    )
                return metrics
            except IntegrityError:
                if attempt == max_attempts:
                    raise
        raise AssertionError("materialization savepoint retry loop exited without result")

    def _stage_derived_metrics(
        self,
        db: Session,
        *,
        analysis_run: AnalysisRun,
        lineage_hash: str,
    ) -> list[DerivedMetric]:
        metrics: list[DerivedMetric] = []
        for result in analysis_run.results:
            self._lock_version_key(db, analysis_run, result)
            version = self._next_version(db, analysis_run, result)
            derived = _derived_metric_from_result(
                analysis_run=analysis_run,
                result=result,
                version=version,
                lineage_hash=lineage_hash,
            )
            db.add(derived)
            metrics.append(derived)
        return metrics

    def _lock_version_key(
        self,
        db: Session,
        analysis_run: AnalysisRun,
        result: AnalysisResult,
    ) -> None:
        bind_getter = getattr(db, "get_bind", None)
        if not callable(bind_getter):
            return
        bind = bind_getter()
        dialect = getattr(getattr(bind, "dialect", None), "name", None)
        if dialect != "postgresql":
            return
        lock_key = _advisory_lock_key(
            analysis_run.run_id,
            result.result_type,
            result.variable_code,
            analysis_run.method_version,
        )
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": lock_key})

    def _next_version(
        self,
        db: Session,
        analysis_run: AnalysisRun,
        result: AnalysisResult,
    ) -> int:
        existing: Sequence[DerivedMetric] = (
            db.query(DerivedMetric)
            .filter(
                DerivedMetric.run_id == analysis_run.run_id,
                DerivedMetric.result_type == result.result_type,
                DerivedMetric.variable_code == result.variable_code,
                DerivedMetric.method_version == analysis_run.method_version,
            )
            .all()
        )
        return max((metric.version for metric in existing), default=0) + 1


def _derived_metric_from_result(
    *,
    analysis_run: AnalysisRun,
    result: AnalysisResult,
    version: int,
    lineage_hash: str,
) -> DerivedMetric:
    return DerivedMetric(
        id=uuid4(),
        run_id=analysis_run.run_id,
        analysis_run_id=analysis_run.id,
        analysis_result_id=result.id,
        result_type=result.result_type,
        measurement_type_id=result.measurement_type_id,
        variable_code=result.variable_code,
        variable_display_name=result.variable_display_name,
        method_version=analysis_run.method_version,
        version=version,
        lineage_hash=lineage_hash,
        value_numeric=_primary_numeric_value(result),
        value_json=_result_payload(result),
        quality_filter=analysis_run.quality_filter,
        input_measurement_ids=analysis_run.input_measurement_ids,
        stale=False,
        created_by=analysis_run.created_by,
    )


def _required_workspace_id(run_record: Run) -> UUID:
    workspace_id = getattr(run_record, "workspace_id", None)
    if workspace_id is None:
        raise ValueError("Derived metric run has no workspace owner")
    return UUID(str(workspace_id))


def _advisory_lock_key(*parts: object) -> int:
    # Length-prefix parts so ("a|b","c") and ("a","b|c") can't collide as a "|" join would.
    payload = "".join(f"{len(text)}:{text}" for text in (str(part) for part in parts))
    return signed_lock_key(payload.encode())


def _primary_numeric_value(result: AnalysisResult) -> float | None:
    scalar_outputs = result.scalar_outputs or {}
    key = PRIMARY_NUMERIC_KEYS.get(result.result_type)
    if key is None:
        return None
    value = scalar_outputs.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _result_payload(result: AnalysisResult) -> dict[str, JsonValue]:
    return {
        "scalar_outputs": json_safe(result.scalar_outputs or {}),
        "series_outputs": json_safe(result.series_outputs or {}),
        "window_outputs": json_safe(result.window_outputs or {}),
        "warnings": json_safe(result.warnings or []),
    }
