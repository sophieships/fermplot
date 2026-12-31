"""Project reusable run settings, save workspace templates and stage independent drafts."""

import re
from typing import Literal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AssayResult,
    AuditAction,
    ConditionAssignment,
    ExperimentDesignUnit,
    FactorDefinitionVersion,
    MeasurementChannel,
    MeasurementType,
    Run,
    RunSolution,
    RunSolutionLine,
    RunTemplate,
    TargetType,
    Unit,
    Vessel,
)
from app.schemas.run_setups import (
    SetupFields,
    SetupPreview,
    SetupSnapshot,
    SetupSource,
    StartRuns,
    TemplateSave,
)
from app.services.audit import stage_required_audit
from app.services.command_receipts import CommandContext, CommandResult
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_drafts import apply_draft_identity, create_draft, taken_names
from app.services.run_solutions import start_recipes
from app.services.solution_recipes import solution_declaration

SETUP_CHANGED = "run_setup_changed"
RUN_NAME_TAKEN = "run_name_taken"
NAME_TAKEN = "run_template_name_taken"


def _planned_conditions(db: Session, run: Run) -> list[str]:
    assignment, factor = ConditionAssignment, FactorDefinitionVersion
    rows = db.execute(
        select(factor.name, assignment.value_numeric, assignment.value_categorical, Unit.symbol)
        .join_from(assignment, ExperimentDesignUnit, ExperimentDesignUnit.id == assignment.unit_id)
        .join(factor, factor.id == assignment.factor_version_id)
        .outerjoin(Unit, Unit.id == factor.unit_id)
        .where(
            assignment.workspace_id == run.workspace_id,
            ExperimentDesignUnit.current_run_id == run.id,
            assignment.kind == "planned",
            assignment.superseded_at.is_(None),
        )
        .order_by(factor.name, factor.id)
    )
    return [
        f"{name} = {number if number is not None else level} {unit or ''}".rstrip()
        for name, number, level, unit in rows
    ]


def _labels(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [label.strip() for label in value if isinstance(label, str) and label.strip()]


def _snapshot(db: Session, run: Run) -> SetupSnapshot:
    metadata = {
        key: value
        for key, value in (run.run_metadata or {}).items()
        if not isinstance(value, str) or value.strip()
    }
    fields = SetupFields(
        strain=run.strain,
        tags=_labels(metadata.get("tags")),
        medium=metadata.get("medium"),
        planned_feeds=metadata.get("planned_feeds"),
        temperature_c=metadata.get("temperature_c"),
        ph=metadata.get("ph"),
        agitation_rpm=metadata.get("agitation_rpm"),
    )
    recipes = {}
    for row in db.scalars(
        select(RunSolution)
        .where(RunSolution.workspace_id == run.workspace_id, RunSolution.run_id == run.id)
        .options(selectinload(RunSolution.lines).joinedload(RunSolutionLine.unit))
    ):
        recipe = solution_declaration(row)
        bottle = recipe.bottle.model_copy(update={"change_hours": []}) if recipe.bottle else None
        recipes[row.id] = recipe.model_copy(update={"lot": None, "bottle": bottle})
    channels = (
        select(MeasurementType.code, MeasurementChannel.unit_symbol)
        .join_from(
            MeasurementChannel,
            MeasurementType,
            MeasurementType.id == MeasurementChannel.measurement_type_id,
        )
        .where(
            MeasurementChannel.run_id == run.id, MeasurementChannel.workspace_id == run.workspace_id
        )
    )
    assays = (
        select(MeasurementType.code, Unit.symbol)
        .join_from(
            AssayResult, MeasurementType, MeasurementType.id == AssayResult.measurement_type_id
        )
        .outerjoin(Unit, Unit.id == AssayResult.unit_id)
        .where(AssayResult.run_id == run.id)
    )
    metrics = {
        f"{code} ({unit})" if unit is not None else code
        for code, unit in db.execute(channels.union(assays))
    }
    return SetupSnapshot(
        fields=fields,
        organism_code=run.organism_code,
        operation_mode=run.operation_mode,
        timezone=run.timezone,
        recipes=recipes,
        metrics=sorted(metrics.union(_labels(metadata.get("planned_metrics")))),
        design_conditions=_planned_conditions(db, run)
        if run.experiment_id
        else _labels(metadata.get("design_conditions")),
    )


def _next_numbers(db: Session, workspace_id: UUID) -> dict[str, int]:
    numbers: dict[str, int] = {}
    for name in db.scalars(
        select(Run.name).where(Run.workspace_id == workspace_id, Run.name.op("~")(" [0-9]+$"))
    ):
        prefix, _, suffix = name.rpartition(" ")
        numbers[prefix] = max(numbers.get(prefix, 1), int(suffix) + 1)
    return numbers


def _preview(db: Session, row: Run | RunTemplate, next_number: int = 1) -> SetupPreview:
    vessel = (
        db.scalar(
            select(Vessel.name).where(
                Vessel.workspace_id == row.workspace_id, Vessel.id == row.vessel_id
            )
        )
        if row.vessel_id
        else None
    )
    setup = _snapshot(db, row) if isinstance(row, Run) else SetupSnapshot.model_validate(row.setup)
    revision = str(row.data_revision if isinstance(row, Run) else row.record_revision)
    digest = canonical_digest(
        [row.name, row.vessel_id, vessel, revision, setup.model_dump(mode="json")], ARTIFACT_V1
    )
    return SetupPreview(
        source=SetupSource(
            kind="run" if isinstance(row, Run) else "run_template", id=row.id, digest=digest
        ),
        name=row.name,
        revision=revision,
        next_number=str(next_number),
        vessel=vessel,
        setup=setup,
    )


def visible_source(
    db: Session,
    workspace_id: UUID,
    kind: Literal["run", "run_template"],
    identity: UUID,
    *,
    lock: bool = False,
) -> Run | RunTemplate:
    model = Run if kind == "run" else RunTemplate
    query = select(model).where(model.id == identity, model.workspace_id == workspace_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = db.scalar(query)
    if row is None:
        raise NotVisible()
    return row


def preview_run(db: Session, workspace_id: UUID, run_id: UUID) -> SetupPreview:
    run = visible_source(db, workspace_id, "run", run_id)
    prefix = re.sub(r" [0-9]+$", "", run.name)
    return _preview(db, run, _next_numbers(db, workspace_id).get(prefix, 1))


def templates(db: Session, workspace_id: UUID) -> list[SetupPreview]:
    numbers = _next_numbers(db, workspace_id)
    return [
        _preview(db, row, numbers.get(row.name, 1))
        for row in db.scalars(
            select(RunTemplate)
            .where(RunTemplate.workspace_id == workspace_id)
            .order_by(RunTemplate.name)
        )
    ]


def _reviewed(
    db: Session, ctx: CommandContext, source: SetupSource
) -> tuple[Run | RunTemplate, SetupSnapshot]:
    row = visible_source(db, ctx.workspace_id, source.kind, source.id, lock=True)
    current = _preview(db, row)
    if current.source != source:
        raise Refusal(
            RefusalKind.CONFLICT,
            SETUP_CHANGED,
            message="The setup changed. Reopen it to review the latest settings.",
        )
    return row, current.setup


def save_template(db: Session, ctx: CommandContext, body: TemplateSave) -> CommandResult:
    source, setup = _reviewed(db, ctx, body.source)
    if body.fields.strain is not None and setup.organism_code is None:
        raise Refusal(
            RefusalKind.INVALID,
            "run_strain_without_organism",
            message="A strain needs an organism.",
        )
    snapshot = setup.model_copy(update={"fields": body.fields}).model_dump(mode="json")
    if isinstance(source, RunTemplate):
        row = source
        before = {"name": row.name, "setup": row.setup}
        if row.name == body.name and row.setup == snapshot:
            return CommandResult(200, "run_template", row.id, row.record_revision, None)
        row.record_revision += 1
    else:
        before = None
        row = RunTemplate(workspace_id=ctx.workspace_id, vessel_id=source.vessel_id)
        db.add(row)
    row.name = body.name
    row.setup = snapshot
    try:
        db.flush()
    except IntegrityError as error:
        if (
            getattr(getattr(error.orig, "diag", None), "constraint_name", None)
            != "uq_run_templates_name"
        ):
            raise
        raise Refusal(
            RefusalKind.CONFLICT,
            NAME_TAKEN,
            message="That template name is in use. Choose another name.",
        ) from error
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=AuditAction.UPDATE if before is not None else AuditAction.CREATE,
        target_type=TargetType.RUN_TEMPLATE,
        target_id=str(row.id),
        before=before,
        after={
            "name": row.name,
            "setup": snapshot,
            "vessel_id": str(row.vessel_id) if row.vessel_id else None,
            "revision": row.record_revision,
        },
        workspace_id=ctx.workspace_id,
    )
    return CommandResult(
        200 if before is not None else 201, "run_template", row.id, row.record_revision, None
    )


def delete_template(
    db: Session, ctx: CommandContext, template_id: UUID, digest: str
) -> CommandResult:
    row, _ = _reviewed(db, ctx, SetupSource(kind="run_template", id=template_id, digest=digest))
    assert isinstance(row, RunTemplate)
    db.execute(
        update(Run)
        .where(Run.workspace_id == ctx.workspace_id, Run.template_id == row.id)
        .values(template_id=None)
    )
    stage_required_audit(
        db,
        ctx=ctx.audit,
        action=AuditAction.DELETE,
        target_type=TargetType.RUN_TEMPLATE,
        target_id=str(row.id),
        workspace_id=ctx.workspace_id,
        before={"name": row.name, "revision": row.record_revision, "setup": row.setup},
    )
    db.delete(row)
    return CommandResult(200, "run_template", row.id, row.record_revision, None)


def start_runs(db: Session, ctx: CommandContext, body: StartRuns) -> CommandResult:
    """Stage the entire batch and return the first draft as the receipt's entry point."""
    source, setup = _reviewed(db, ctx, body.source)
    conflicts = taken_names(db, ctx.workspace_id, {row.name for row in body.runs})
    if conflicts:
        raise Refusal(
            RefusalKind.CONFLICT,
            RUN_NAME_TAKEN,
            message=f"Already in use: {', '.join(sorted(conflicts))}. Choose different run names.",
        )
    ids = []
    for fields in body.runs:
        metadata = fields.model_dump(mode="json", exclude={"name", "strain"})
        metadata.update(planned_metrics=setup.metrics, design_conditions=setup.design_conditions)
        if isinstance(source, RunTemplate):
            metadata.update(
                template_name=source.name,
                template_revision=source.record_revision,
                template_id=str(source.id),
            )
        run = create_draft(
            db,
            workspace_id=ctx.workspace_id,
            name=fields.name,
            timezone=setup.timezone,
            run_metadata=metadata,
        )
        apply_draft_identity(db, ctx, run, setup.organism_code, fields.strain, setup.operation_mode)
        run.vessel_id = source.vessel_id
        if isinstance(source, RunTemplate):
            run.template_id = source.id
        db.flush()
        start_recipes(db, ctx, run, setup.recipes)
        ids.append(run.id)
        stage_required_audit(
            db,
            ctx=ctx.audit,
            action=AuditAction.CREATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            after={
                "source": body.source.model_dump(mode="json"),
                "name": run.name,
                "metadata": metadata,
                "organism_code": run.organism_code,
                "strain": run.strain,
                "operation_mode": run.operation_mode,
                "vessel_id": str(run.vessel_id) if run.vessel_id else None,
            },
            workspace_id=ctx.workspace_id,
        )
    revisions = bump_run_data_revisions(db, workspace_id=ctx.workspace_id, run_ids=ids)
    return CommandResult(
        201, "run", ids[0], next(r.data_revision for r in revisions if r.run_id == ids[0]), None
    )
