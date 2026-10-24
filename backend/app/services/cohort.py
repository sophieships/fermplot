"""Select the home and reference runs in a prepared study."""

from sqlalchemy import and_, case, func, literal, or_, select

from app.core.run_status import ARCHIVED_RUN_STATUS
from app.kernel.refusals import RefusalKind
from app.models.domain import ExperimentDesignUnit, ExperimentReferenceRun, Run
from app.services.experiment_refusals import ExperimentRefused


def resolve_cohort(db, workspace_id, experiment_id, selection):
    """Resolve the selected runs and their cohort roles."""
    references = db.execute(
        select(
            ExperimentReferenceRun.run_id,
            ExperimentReferenceRun.label,
            ExperimentReferenceRun.removed_at,
        )
        .where(
            ExperimentReferenceRun.workspace_id == workspace_id,
            ExperimentReferenceRun.experiment_id == experiment_id,
            ExperimentReferenceRun.run_id.in_(selection.reference_run_ids),
        )
        .distinct(ExperimentReferenceRun.run_id)
        .order_by(
            ExperimentReferenceRun.run_id,
            ExperimentReferenceRun.added_at.desc(),
            ExperimentReferenceRun.id.desc(),
        )
    ).all()
    if {row.run_id for row in references} != set(selection.reference_run_ids):
        raise ExperimentRefused("not_found", RefusalKind.NOT_FOUND)
    reference_ids = [row.run_id for row in references]
    unit = ExperimentDesignUnit
    query = (
        select(
            Run.id,
            Run.name,
            Run.data_revision,
            (Run.status == ARCHIVED_RUN_STATUS).label("archived"),
            case(
                (Run.experiment_id == experiment_id, literal("home")), else_=literal("reference")
            ).label("membership"),
            unit.id.label("unit_id"),
            unit.label,
            unit.position,
            unit.sample_role,
            unit.design_role,
            unit.block_label,
            unit.replicate_group,
            unit.replicate_kind,
            unit.placement,
        )
        .outerjoin(
            unit,
            and_(
                unit.workspace_id == workspace_id,
                unit.experiment_id == experiment_id,
                unit.current_run_id == Run.id,
                unit.retired_at.is_(None),
            ),
        )
        .where(
            Run.workspace_id == workspace_id,
            or_(Run.experiment_id == experiment_id, Run.id.in_(reference_ids)),
        )
    )
    if selection.run_ids is not None:
        query = query.where(Run.id.in_(selection.run_ids))
        count = db.scalar(select(func.count()).select_from(query.subquery()))
        if count != len(selection.run_ids):
            raise ExperimentRefused("not_found", RefusalKind.NOT_FOUND)
    return query, {row.run_id: row for row in references}
