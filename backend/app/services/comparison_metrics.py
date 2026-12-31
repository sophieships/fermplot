"""Available metrics for the Compare picker, independent of the plotted selection."""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    Acquisition,
    AssayResult,
    MeasurementChannel,
    MeasurementType,
    Unit,
)
from app.schemas.auth import Principal
from app.schemas.runs import ComparisonMetricList, RunComparisonMetric
from app.services.channel_fetch import stored_channel_metadata_statement
from app.services.channel_overrides import read_overrides
from app.services.run_companions import (
    admitted_assays,
    assay_selection,
    kinded_run_event_summary,
    read_cohort_events,
)
from app.services.run_comparison import run_summary_from_model
from app.services.scientific_catalog import (
    scientific_metric_definitions,
    unit_evidence_fingerprints,
)
from app.services.series_queries import resolve_series_scope
from app.services.stored_channel_eligibility import stored_channel_ineligibility


def comparison_channel_metrics(
    db: Session, workspace_id: UUID, run_ids: list[str], fingerprints: dict[str, str]
) -> set[tuple[UUID, str, str | None]]:
    """Find native series with a usable point, without reading times or values."""
    row = MeasurementChannel
    rows = db.execute(
        stored_channel_metadata_statement(workspace_id, run_ids=run_ids).add_columns(
            row.quality.is_(None), row.value_condition.is_(None), row.row_index[1]
        )
    ).all()
    overrides = read_overrides(
        db, workspace_id, {(r[0].data_source_id, r[0].column_name) for r in rows}
    )
    available = {}
    gaps = set()
    mixed = {}
    for channel, _, _, code, _, _, _, _, unit, _, gap, good, finite, first in rows:
        key = (
            channel.run_id,
            channel.acquisition_id,
            channel.measurement_type_id,
            channel.measurement_type_version,
            channel.unit_id,
            unit,
        )
        if gap:
            gaps.add(key)
            continue
        eligibility = stored_channel_ineligibility(channel, unit_fingerprints=fingerprints)
        if eligibility.reason is not None and not eligibility.reviewed:
            continue
        changes = overrides.get((channel.data_source_id, channel.column_name), [])
        metric = (channel.run_id, code, unit)
        if good and finite and not changes and eligibility.at(first) is None:
            available[key] = metric
        else:
            mixed[channel.id] = (key, metric, changes, eligibility)

    # A reviewed row can be missing or marked bad. Intersect only the row identifiers
    # and sparse status flags for chunks where the first row did not prove availability.
    if mixed:
        for identifier, indices, qualities, conditions in db.execute(
            select(row.id, row.row_index, row.quality, row.value_condition).where(
                row.workspace_id == workspace_id, row.id.in_(list(mixed))
            )
        ):
            key, metric, changes, eligibility = mixed[identifier]
            edited = {
                change.row_index: change.quality for change in changes if change.quality is not None
            }
            if any(
                (conditions is None or conditions[i] == 0)
                and edited.get(
                    index, CHANNEL_QUALITY_CODES[qualities[i] if qualities is not None else 0]
                )
                in DEFAULT_QUALITY_FILTER
                and eligibility.at(index) is None
                for i, index in enumerate(indices)
            ):
                available[key] = metric
    return {metric for key, metric in available.items() if key not in gaps}


def comparison_metrics(db: Session, actor: Principal, run_ids: list[str]) -> ComparisonMetricList:
    """List the same metrics as an unanchored comparison, including unplaced numeric assays."""
    scope = resolve_series_scope(db, actor, run_ids, missing_code="comparison_runs_not_found")
    channels = comparison_channel_metrics(
        db, active_workspace(actor).id, run_ids, unit_evidence_fingerprints(db)
    )
    members: dict[str, set[str]] = defaultdict(set)
    units: dict[str, set[str]] = defaultdict(set)
    for run_id, code, symbol in channels:
        members[code].add(str(run_id))
        if symbol is not None:
            units[code].add(symbol)

    query, projection, reason = assay_selection(db, run_ids, metric_codes=None)
    independent = query.filter(~projection, Acquisition.source_kind == "assay")
    numeric = AssayResult.canonical_value_numeric
    assays = admitted_assays(independent, reason, DEFAULT_QUALITY_FILTER).filter(
        numeric > float("-inf"), numeric < float("inf")
    )
    symbols = dict(db.execute(select(Unit.id, Unit.symbol)).all())
    for owner, name, unit_id in assays.with_entities(
        AssayResult.run_id, MeasurementType.code, AssayResult.canonical_unit_id
    ).distinct():
        members[name].add(str(owner))
        if unit_id in symbols:
            units[name].add(symbols[unit_id])

    names = dict(
        db.execute(
            select(MeasurementType.code, MeasurementType.name).where(
                MeasurementType.code.in_(list(members))
            )
        ).all()
    )
    return ComparisonMetricList(
        runs=[run_summary_from_model(run) for run in scope.runs],
        events=read_cohort_events(db, run_ids, kinded_run_event_summary),
        metrics=[
            RunComparisonMetric(
                variable_name=metric["code"],
                variable_display_name=names[metric["code"]],
                measurement_category=metric["measurement_category"],
                units=sorted(units[metric["code"]]),
                run_ids=[run for run in run_ids if run in members[metric["code"]]],
            )
            for metric in scientific_metric_definitions(db)
            if metric["code"] in members
        ],
    )
