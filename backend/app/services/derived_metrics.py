"""Materialize run-scoped derived metrics from persisted analysis outputs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import logging
from typing import cast
from uuid import UUID, uuid4

import numpy as np
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.quality import normalize_quality_filter, quality_matches_filter
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    AuditAction,
    DerivedMetric,
    Measurement,
    Run,
    TargetType,
)
from app.services.analysis_results import AnalysisService, DEFAULT_QUALITY_FILTER
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.audit_snapshots import JsonValue, derived_metric_materialization_snapshot


logger = logging.getLogger(__name__)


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
    """Label the unit of a derived metric's own value, or ``None`` when unknowable.

    A derived-metric row stores a bare number. The units of the series it was computed
    from live on the parent analysis run's ``selected_variables`` snapshot, which each
    analysis method keys by the role it consumed (``analysis_methods.py``, the
    ``selected_variables=`` argument of each ``AnalysisMethodResult``), merged per run in
    ``AnalysisService._run_analysis``. The metrics list alone cannot label its own numbers.

    The label describes the *computed* value, which is not the source variable's unit: a
    growth rate calculated from a ``g/L`` biomass series is a per-hour slope, not ``g/L``.
    This composes display labels from units the ingest already recorded and never converts
    a value, so it is not a second unit framework (``docs/contracts/metric-identity.md``,
    "Unit normalization").

    Args:
        result_type: The metric's analysis output type.
        selected_variables: The parent analysis run's selected-variable snapshot.
        analysis_run_id: The run that snapshot came from, named in a damage warning.

    Returns:
        ``"1/h"`` for a growth rate, whatever the run recorded. For the composed types a
        display unit, or ``None`` when the run recorded no unit for any role the label
        composes from. ``None`` for a result type with no scalar value, and for a scalar
        result type this function has no rule for.
    """
    context = {"analysis_run_id": str(analysis_run_id) if analysis_run_id else None}
    if result_type == "growth_rate":
        # The slope of ln(biomass) against time (`app/core/calculations.py`,
        # `calculate_growth_rate`), and analysis reads time from `Measurement.time_hours`
        # (`app/services/analysis_results.py`, `_group_measurements_by_variable`). Per-hour
        # whatever the biomass unit is, so this branch never consults the snapshot.
        return "1/h"
    if result_type == "productivity":
        # product_formed / elapsed_time_hours (`app/core/calculations.py`,
        # `calculate_productivity`).
        product = _role_unit(selected_variables, "product", result_type=result_type, **context)
        return f"{product}/h" if product else None
    if result_type == "yield":
        # product_formed / substrate_consumed (`app/core/calculations.py`,
        # `calculate_yield`).
        product = _role_unit(selected_variables, "product", result_type=result_type, **context)
        substrate = _role_unit(
            selected_variables, "substrate", result_type=result_type, **context
        )
        if product is None or substrate is None:
            return None
        return f"{product}/{_as_denominator(substrate)}"
    if result_type in PRIMARY_NUMERIC_KEYS:
        # The branches above and PRIMARY_NUMERIC_KEYS enumerate the same scalar result
        # types. A new scalar that reaches here would render as an unlabelled number, so
        # the drift is reported rather than absorbed.
        logger.warning(
            "No unit rule for scalar result type",
            extra={"result_type": result_type},
        )
    # Everything else — today only `peaks`, which is series-only and records no selected
    # variable at all (`app/services/analysis_methods.py`, PeakMethod) — has no scalar
    # value for a unit to describe.
    return None


def _role_unit(
    selected_variables: Mapping[str, object] | None,
    role: str,
    *,
    result_type: str,
    analysis_run_id: str | None,
) -> str | None:
    # Silent: every list-read path that produces a non-Mapping snapshot has already been
    # reported by `_SelectedVariablesCache._load`. The recompute endpoint skips that cache
    # (it holds its own run), but it also just wrote the snapshot it is passing.
    if not isinstance(selected_variables, Mapping):
        return None
    context = {"role": role, "result_type": result_type, "analysis_run_id": analysis_run_id}
    if role not in selected_variables:
        # A method records the role it consumed on the same return that emits the result
        # spec (`analysis_methods.py`, YieldMethod/ProductivityMethod), so a metric of this
        # type whose run never named the role is damaged lineage, not a missing unit.
        logger.warning(
            "Analysis run has no %s variable for a %s metric",
            role,
            result_type,
            extra=context,
        )
        return None
    snapshot = selected_variables.get(role)
    if not isinstance(snapshot, Mapping):
        # `analysis_variable_snapshot` always writes an object, so this is the same damage
        # class as a non-object run snapshot rather than a variable without a unit.
        logger.warning(
            "Selected-variable snapshot for role %s is not an object",
            role,
            extra={**context, "type": type(snapshot).__name__},
        )
        return None
    unit = snapshot.get("unit")
    # `AnalysisVariableSnapshot.unit` is `str | None`, so a null or blank one is an honest
    # "the ingest recorded none", not a failure.
    if not isinstance(unit, str) or not unit.strip():
        return None
    return unit.strip()


class _SelectedVariablesCache:
    """Resolve each metric's parent analysis-run variable snapshot at most once.

    Every metric a recompute writes shares one analysis run, so the rows a later list read
    returns normally do too and the per-row lookup collapses to a single fetch. (Recompute
    itself never comes through here: it already holds the run it produced.)

    The id is the metric row's own ``analysis_run_id`` FK and only a unit label is read
    from it, so this deliberately does not re-scope by workspace: a derived metric whose
    analysis run crosses runs or workspaces is rejected in the database by
    ``fermplot_check_derived_metric_workspace`` (defined in the frozen baseline,
    ``alembic/baseline/schema.sql``, until a later revision replaces it).
    """

    def __init__(self, db: Session):
        self._db = db
        self._by_analysis_run_id: dict[UUID, Mapping[str, object] | None] = {}

    def get(self, analysis_run_id: UUID | None) -> Mapping[str, object] | None:
        """Return the selected-variable snapshot for one analysis run, if it has one."""
        # Deleting an analysis run would null the FK (`ondelete="SET NULL"`), so a null id
        # is an orphaned metric — nothing to report, and nothing this app can produce
        # either: analysis runs are never deleted, only written.
        if analysis_run_id is None:
            return None
        if analysis_run_id not in self._by_analysis_run_id:
            self._by_analysis_run_id[analysis_run_id] = self._load(analysis_run_id)
        return self._by_analysis_run_id[analysis_run_id]

    def _load(self, analysis_run_id: UUID) -> Mapping[str, object] | None:
        analysis_run = self._db.get(AnalysisRun, analysis_run_id)
        if analysis_run is None:
            # Nothing in the app deletes an analysis run, and a delete would null this FK
            # rather than leave it dangling, so a non-null id with no row is referential
            # damage — not "this metric has no unit". Degrade to unlabelled, but say so.
            logger.warning(
                "Derived metric references a missing analysis run",
                extra={"analysis_run_id": str(analysis_run_id)},
            )
            return None
        snapshot = analysis_run.selected_variables
        if snapshot is None:
            # `AnalysisService._persist` is the only writer and always stores an object —
            # `{}` when no method matched a role — so a NULL is a run this service did not
            # write, and every unit on it is silently lost.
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
    # Division is left-associative, so an unparenthesised g/L/g/L keeps dividing —
    # ((g/L)/g)/L, i.e. 1/L² — where the ratio means g/L/(g/L). Only `/`, a space and `*`
    # are treated as compound, so a unit written with `·` or `^` would still slip through
    # bare; the units this codebase records use `/`.
    return f"({unit})" if any(token in unit for token in ("/", " ", "*")) else unit


@dataclass(frozen=True)
class DerivedMetricRead:
    """Latest derived metric plus the freshness, filters and unit resolved at read time."""

    metric: DerivedMetric
    stale: bool
    current_lineage_hash: str
    requested_quality_filter: tuple[str, ...]
    computed_quality_filter: tuple[str, ...] | None
    # Required, not defaulted: a read path that forgets to resolve a unit would otherwise be
    # indistinguishable from one that resolved it to "unknown". `None` has to be written.
    unit: str | None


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
        """Hash current curated Measurement inputs for freshness checks."""
        effective_quality_filter = normalize_quality_filter(
            quality_filter,
            default=DEFAULT_QUALITY_FILTER,
        )
        query = db.query(Measurement).filter(Measurement.run_id == run_id)
        if workspace_id is not None:
            query = query.filter(Measurement.workspace_id == workspace_id)
        rows: Sequence[Measurement] = query.order_by(Measurement.id).all()
        payload = [
            {
                "id": str(row.id),
                "measurement_type_id": str(row.measurement_type_id),
                "measurement_type_version": row.measurement_type_version,
                "quality": row.quality,
                "time_hours": row.time_hours,
                "value_numeric": row.value_numeric,
                "value_text": row.value_text,
                "value_json": _json_safe(row.value_json),
            }
            for row in rows
            if quality_matches_filter(row.quality, effective_quality_filter)
        ]
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def latest_for_run(
        self,
        db: Session,
        *,
        run_id: UUID,
        quality_filter: tuple[str, ...] | None = DEFAULT_QUALITY_FILTER,
        workspace_id: UUID | None = None,
    ) -> list[DerivedMetricRead]:
        """Return the latest derived metric version per run/result/method key."""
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
            .filter(DerivedMetric.run_id == run_id)
            .order_by(DerivedMetric.version.desc(), DerivedMetric.created_at.desc())
            .all()
        )
        latest: dict[tuple[str, str | None, str], DerivedMetric] = {}
        for row in rows:
            computed_quality_filter = normalize_quality_filter(row.quality_filter)
            if computed_quality_filter != requested_quality_filter:
                continue
            key = (row.result_type, row.variable_code, row.method_version)
            if key not in latest:
                latest[key] = row
        selected_variables = _SelectedVariablesCache(db)
        return [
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
            # Run-less analysis runs have nothing to materialize; retry exhaustion
            # below re-raises instead of returning this empty result.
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
                # Fail loudly on a non-Session db instead of silently skipping rollback.
                if not hasattr(db, "rollback"):
                    raise TypeError(
                        f"materialize_analysis_run requires a Session-like db with "
                        f"rollback(); got {type(db).__name__}"
                    )
                db.rollback()
                if attempt == max_attempts:
                    raise
        # Unreachable: the loop always returns or re-raises on the final attempt.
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
    digest = hashlib.sha256(payload.encode()).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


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
        "scalar_outputs": _json_safe(result.scalar_outputs or {}),
        "series_outputs": _json_safe(result.series_outputs or {}),
        "window_outputs": _json_safe(result.window_outputs or {}),
        "warnings": _json_safe(result.warnings or []),
    }


def _json_safe(value: object) -> JsonValue:
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, np.generic):
        return cast(JsonValue, value.item())
    return cast(JsonValue, value)
