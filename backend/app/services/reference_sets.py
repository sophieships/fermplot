from math import isfinite
from statistics import median
from uuid import UUID, uuid4

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import AuditAction, ReferenceMember, ReferenceSet, Run, TargetType
from app.schemas.auth import Principal
from app.schemas.reference_sets import (
    ReferenceBand,
    ReferenceComparison,
    ReferenceCreate,
    ReferenceSetRead,
)
from app.schemas.run_comparison_treatments import TreatmentPanel
from app.schemas.runs import RunComparisonRequest
from app.schemas.series import EventOccurrence
from app.services.audit import log_event
from app.services.bracketed_linear import BracketedArray
from app.services.channel_decimation import GAP_FACTOR
from app.services.command_receipts import CommandContext, CommandResult
from app.services.comparison_assays import with_comparison_assays
from app.services.comparison_collectors import ComparisonCollectors
from app.services.comparison_treatments import ComparisonTraces, check_reading_limit
from app.services.series_queries import SeriesSelection, prepare_series, resolve_series_scope
from app.services.treatment_statistics import treatment_values


def reference_sets(
    db: Session, workspace_id: UUID, set_id: UUID | None = None
) -> list[ReferenceSetRead]:
    query = (
        select(
            ReferenceSet.id,
            ReferenceSet.name,
            func.array_agg(Run.id),
            func.bool_or(Run.status == ARCHIVED_RUN_STATUS),
        )
        .select_from(ReferenceSet)
        .join(ReferenceMember)
        .join(Run, Run.id == ReferenceMember.run_id)
        .where(ReferenceSet.workspace_id == workspace_id)
        .group_by(ReferenceSet.id)
        .order_by(ReferenceSet.name)
    )
    if set_id is not None:
        query = query.where(ReferenceSet.id == set_id)
    return [
        ReferenceSetRead(id=key, name=name, run_ids=sorted(ids), archived=archived)
        for key, name, ids, archived in db.execute(query)
    ]


def create_set(db: Session, context: CommandContext, body: ReferenceCreate) -> CommandResult:
    workspace = context.workspace_id
    runs = db.scalars(
        select(Run.id)
        .where(
            Run.workspace_id == workspace,
            Run.id.in_(body.run_ids),
            Run.status != ARCHIVED_RUN_STATUS,
        )
        .order_by(Run.id)
        .with_for_update()
    ).all()
    if len(runs) != len(body.run_ids):
        raise Refusal(RefusalKind.NOT_FOUND, "not_found")
    key = db.scalar(
        insert(ReferenceSet)
        .values(id=uuid4(), workspace_id=workspace, name=body.name)
        .on_conflict_do_nothing(index_elements=["workspace_id", "name"])
        .returning(ReferenceSet.id)
    )
    if key is None:
        raise Refusal(
            RefusalKind.CONFLICT,
            "reference_name_taken",
            message="Choose another reference set name.",
        )
    db.add_all(ReferenceMember(set_id=key, workspace_id=workspace, run_id=rid) for rid in runs)
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.REFERENCE_SET,
        target_id=str(key),
        after=body.model_dump(mode="json"),
        workspace_id=workspace,
        strict=True,
    )
    return CommandResult(
        status_code=201,
        result_kind="reference_set",
        result_id=key,
        record_revision=1,
        context_revision=None,
    )


def reference_band(
    panel: TreatmentPanel, target: BracketedArray, members: dict[UUID, BracketedArray]
) -> ReferenceBand:
    """Evaluate the observed range at every sample time and break unsupported spans."""
    traces = [target, *members.values()]
    grid = np.unique(np.concatenate([trace.times for trace in traces]))
    # Endpoints can both have three readings even if fewer than three span the interval.
    edges = np.unique(
        np.concatenate(
            [trace.times[~np.isfinite(trace.values)] for trace in traces]
            + [trace.times[[0, -1]] for trace in traces]
        )
    )
    breaks = np.isin(grid[:-1], edges) | np.isin(grid[1:], edges)
    for trace in traces:
        if trace.capped and trace.median is not None:
            gaps = np.diff(trace.times) > GAP_FACTOR * trace.median
            breaks |= np.isin(grid[:-1], trace.times[:-1][gaps])
    grid = np.union1d(grid, (grid[:-1][breaks] + grid[1:][breaks]) / 2)
    values = target.at(grid)
    actual = np.isin(grid, target.times)
    sampled = {str(key): trace.at(grid) for key, trace in members.items()}
    band = ReferenceBand(
        panel=panel,
        hours=grid.tolist(),
        target=[],
        n=[],
        low=[],
        median=[],
        high=[],
        individual={},
        differences={},
    )
    for i, column in enumerate(zip(*sampled.values(), strict=True)):
        points = [float(v) for v in column if isfinite(v)]
        stats = treatment_values(points)
        band.n.append(stats["n"])
        low, high = stats["min"], stats["max"]
        supported = len(points) >= 3
        band.low.append(low if supported else None)
        band.high.append(high if supported else None)
        band.median.append(median(points) if supported else None)
        y = float(values[i])
        band.target.append(y if isfinite(y) else None)
        if supported and actual[i] and isfinite(y) and low is not None and high is not None:
            if y < low or y > high:
                band.differences[i] = y - (low if y < low else high)
    for key, series in sampled.items():
        sparse = [
            float(v) if n < 3 and isfinite(v) else None for v, n in zip(series, band.n, strict=True)
        ]
        if any(v is not None for v in sparse):
            band.individual[key] = sparse
    return band


def compare_reference(
    db: Session,
    actor: Principal,
    set_id: UUID,
    run_id: UUID,
    anchor: str | None,
    occurrence: EventOccurrence,
) -> ReferenceComparison:
    """Read all inputs together so a reference never outlives its run revisions."""
    workspace = active_workspace(actor).id
    sets = reference_sets(db, workspace, set_id)
    if not sets:
        raise Refusal(RefusalKind.NOT_FOUND, "not_found")
    reference = sets[0]
    if run_id in reference.run_ids:
        raise Refusal(
            RefusalKind.INVALID,
            "reference_includes_target",
            message="Choose a set without this run.",
        )
    ids = [str(key) for key in [run_id, *reference.run_ids]]
    scope = resolve_series_scope(db, actor, ids, missing_code="not_found")
    if any(run.status == ARCHIVED_RUN_STATUS for run in scope.runs):
        raise Refusal(
            RefusalKind.CONFLICT,
            "reference_archived",
            message="A run was archived. Choose a different set or restore the run.",
        )
    request = RunComparisonRequest(series_representation="acquisition-v2", run_ids=ids)
    check_reading_limit(db, request, workspace)
    traces = ComparisonTraces(request)
    prepared = prepare_series(
        db,
        actor,
        scope,
        SeriesSelection(
            run_ids=tuple(ids),
            qualities=DEFAULT_QUALITY_FILTER,
            point_budget=request.max_points_per_series,
            event_anchor_kind=anchor,
            occurrence=occurrence,
        ),
        collector=ComparisonCollectors(None, traces),
    )
    with_comparison_assays(db, prepared, traces)
    bands = []
    for panel, rows in traces.panels():
        eligible = {key: item[0] for key, item in rows.items() if isinstance(item, tuple)}
        target = eligible.pop(run_id, None)
        if target is not None and eligible:
            bands.append(reference_band(panel, target, eligible))
    return ReferenceComparison(
        input_revisions=list(scope.input_revisions),
        names={str(run.id): run.name for run in scope.runs},
        anchor=prepared.event_alignment.label if prepared.event_alignment else None,
        bands=bands,
    )
