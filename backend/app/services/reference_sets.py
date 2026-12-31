from uuid import UUID, uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import active_workspace, assert_record_revision
from app.core.feed_rates import FEED_RATES
from app.core.quality import DEFAULT_QUALITY_FILTER
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    MeasurementType,
    MetricRevision,
    ReferenceMember,
    ReferenceSet,
    Run,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.reference_sets import (
    ReferenceComparison,
    ReferenceCreate,
    ReferenceSetRead,
    WithheldMetric,
)
from app.schemas.run_comparison_treatments import TreatmentPanel
from app.schemas.series import EventOccurrence
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.comparison_assays import with_comparison_assays
from app.services.comparison_collectors import ComparisonCollectors
from app.services.comparison_treatments import ComparisonTraces, check_reading_limit
from app.services.reference_band import DISPLAY_POINTS, reference_band
from app.services.series_queries import SeriesSelection, prepare_series, resolve_series_scope


def reference_sets(
    db: Session, workspace_id: UUID, set_id: UUID | None = None
) -> list[ReferenceSetRead]:
    query = (
        select(
            ReferenceSet.id,
            ReferenceSet.name,
            ReferenceSet.record_revision,
            func.jsonb_object_agg(Run.id, Run.name),
            func.array_agg(Run.id).filter(Run.status == ARCHIVED_RUN_STATUS),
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
        ReferenceSetRead(
            id=key,
            name=name,
            record_revision=str(revision),
            run_ids=sorted(names),
            names=names,
            archived=bool(archived),
            archived_run_ids=sorted(archived or []),
        )
        for key, name, revision, names, archived in db.execute(query)
    ]


def visible_set(db: Session, workspace: UUID, key: UUID, *, lock: bool = False) -> ReferenceSet:
    query = select(ReferenceSet).where(
        ReferenceSet.workspace_id == workspace, ReferenceSet.id == key
    )
    row = db.scalar(
        query.with_for_update().execution_options(populate_existing=True) if lock else query
    )
    if row is None:
        raise Refusal(RefusalKind.NOT_FOUND, "not_found")
    return row


def save_set(
    db: Session, context: CommandContext, body: ReferenceCreate, key: UUID | None = None
) -> CommandResult:
    workspace = context.workspace_id
    before = None
    if key is None:
        row = ReferenceSet(id=uuid4(), workspace_id=workspace, name=body.name, record_revision=1)
    else:
        row = visible_set(db, workspace, key, lock=True)
        assert_record_revision(
            "reference_set", key, row.record_revision, context.request.precondition
        )
        [saved] = reference_sets(db, workspace, key)
        before = saved.model_dump(mode="json", include={"name", "run_ids"})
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
    after = body.model_dump(mode="json")
    if before != after:
        if key is None:
            db.add(row)
        else:
            db.execute(
                delete(ReferenceMember).where(
                    ReferenceMember.set_id == key, ReferenceMember.workspace_id == workspace
                )
            )
            row.name = body.name
            row.record_revision += 1
        try:
            db.flush()
        except IntegrityError as exc:
            if (
                getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
                != "reference_sets_workspace_id_name_key"
            ):
                raise
            raise Refusal(
                RefusalKind.CONFLICT,
                "reference_name_taken",
                message="Choose another reference set name.",
            ) from exc
        db.add_all(
            ReferenceMember(set_id=row.id, workspace_id=workspace, run_id=rid) for rid in runs
        )
        log_event(
            db,
            ctx=context.audit,
            action=AuditAction.CREATE if key is None else AuditAction.UPDATE,
            target_type=TargetType.REFERENCE_SET,
            target_id=str(row.id),
            before=before,
            after=after,
            workspace_id=workspace,
            strict=True,
        )
    return CommandResult(
        status_code=201 if key is None else 200,
        result_kind="reference_set",
        result_id=row.id,
        record_revision=row.record_revision,
        context_revision=None,
    )


def _stepped_metrics(db: Session, panels: set[TreatmentPanel]) -> set[tuple[UUID, int | None]]:
    kinds = {*FEED_RATES, "inlet_gas_flow_setpoint"}
    ids = {p.metric_id for p in panels if p.source_kind == "timeseries"}
    current = select(MeasurementType.id, MeasurementType.current_version).where(
        MeasurementType.id.in_(ids), MeasurementType.quantity_kind.in_(kinds)
    )
    history = select(MetricRevision.measurement_type_id, MetricRevision.version).where(
        MetricRevision.measurement_type_id.in_(ids),
        MetricRevision.snapshot["quantity_kind"].as_string().in_(kinds),
    )
    return {(key, version) for key, version in db.execute(current.union_all(history))}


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
    check_reading_limit(db, ids, workspace)
    traces = ComparisonTraces()
    prepared = prepare_series(
        db,
        actor,
        scope,
        SeriesSelection(
            run_ids=tuple(ids),
            qualities=DEFAULT_QUALITY_FILTER,
            point_budget=DISPLAY_POINTS,
            event_anchor_kind=anchor,
            occurrence=occurrence,
        ),
        collector=ComparisonCollectors(None, traces),
    )
    prepared, _ = with_comparison_assays(db, prepared, traces)
    alignment = prepared.event_alignment
    unaligned = {a.run_id for a in alignment.anchors if a.status != "found"} if alignment else set()
    panels = dict(traces.panels())
    stepped = _stepped_metrics(db, set(panels))
    bands = []
    withheld = []
    for panel, rows in panels.items():
        eligible = {key: item[0] for key, item in rows.items() if isinstance(item, tuple)}
        target = eligible.pop(run_id, None)
        reasons = {}
        for key in (run_id, *reference.run_ids):
            if key in unaligned:
                reasons[str(key)] = "no_anchor"
            elif key in rows:
                entry = rows[key]
                if isinstance(entry, str):
                    reasons[str(key)] = entry
            else:
                reasons[str(key)] = "no_readings"
                for other, others in panels.items():
                    if other.metric_id == panel.metric_id and key in others:
                        reasons[str(key)] = (
                            "other_version"
                            if other.metric_version != panel.metric_version
                            else "other_unit"
                            if other.unit_id != panel.unit_id
                            else "other_series"
                        )
                        break
        if target is None or not eligible:
            withheld.append(
                WithheldMetric(
                    panel=panel,
                    reason=reasons.pop(str(run_id), "no_matching_references"),
                    excluded=reasons,
                )
            )
            continue
        bands.append(
            reference_band(
                panel,
                run_id,
                target,
                eligible,
                reasons,
                hold=panel.source_kind == "timeseries"
                and (panel.metric_id, panel.metric_version) in stepped,
            )
        )
    return ReferenceComparison(
        input_revisions=list(scope.input_revisions),
        record_revision=reference.record_revision,
        names={str(run.id): run.name for run in scope.runs},
        anchor=alignment.label if alignment else None,
        bands=bands,
        withheld=withheld,
    )
