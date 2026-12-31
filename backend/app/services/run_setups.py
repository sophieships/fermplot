"""Project reusable run settings, save workspace templates and stage independent drafts."""

import re
from dataclasses import replace
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.kernel.wire import versioned_etag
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
from app.services.experiment_design import check_design_visibility
from app.services.experiment_membership import bind_executions
from app.services.experiments import assert_experiment_editable, visible_experiment
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.run_drafts import apply_draft_identity, create_draft, taken_names
from app.services.run_solutions import start_recipes
from app.services.solution_recipes import solution_declaration
from app.services.vessels import visible_vessel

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
        planned_sampling_times=metadata.get("planned_sampling_times"),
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


def _medium_recipes(setup: SetupSnapshot) -> set[str]:
    # A recipe that uses the old medium as a stock cannot be rebuilt without it.
    medium = (setup.fields.medium or "").casefold()
    omit = {
        key
        for key, recipe in setup.recipes.items()
        if recipe.name.casefold() in {medium, "medium", f"{medium} medium"}
    }
    while omit:
        dependent = {
            key
            for key, recipe in setup.recipes.items()
            if any(line.kind == "solution" and line.solution_id in omit for line in recipe.lines)
        }
        if dependent <= omit:
            break
        omit.update(dependent)
    return {setup.recipes[key].name for key in omit}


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
        vessel_id=row.vessel_id,
        medium_recipes=sorted(_medium_recipes(setup)),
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


def check_start_visibility(db: Session, workspace_id: UUID, body: StartRuns) -> None:
    for source in body.sources():
        visible_source(db, workspace_id, source.kind, source.id)
    if body.experiment:
        targets = [row.assignment for row in body.runs if row.assignment]
        check_design_visibility(
            db,
            workspace_id,
            body.experiment.id,
            {
                "units": [{"id": str(target.unit_id)} for target in targets],
                "assignments": [
                    item.model_dump(mode="json") for target in targets for item in target.values
                ],
            },
        )
        for vessel in sorted({target.vessel_id for target in targets if target.vessel_id}):
            visible_vessel(db, workspace_id, vessel, lock=True, share=True)


def _bind_drafts(
    db: Session, ctx: CommandContext, body: StartRuns, ids: list[UUID]
) -> CommandResult:
    assert body.experiment
    experiment_id = body.experiment.id
    planned = {}
    cell = ConditionAssignment
    for item in db.scalars(
        select(cell).where(
            cell.workspace_id == ctx.workspace_id,
            cell.experiment_id == experiment_id,
            cell.unit_id.in_(
                [
                    r.assignment.unit_id
                    for r in body.runs
                    if r.assignment and r.assignment.copy_label is not None
                ]
            ),
            cell.kind == "planned",
            cell.superseded_at.is_(None),
        )
    ):
        planned.setdefault(item.unit_id, {})[item.factor_id] = (
            item.value_numeric,
            item.value_categorical,
        )
    bindings = []
    for run_id, row in zip(ids, body.runs, strict=True):
        target = row.assignment
        assert target
        if target.copy_label is None:
            bindings.append({"run_id": str(run_id), "unit_id": str(target.unit_id)})
            continue
        original = db.get(ExperimentDesignUnit, target.unit_id)
        assert original is not None and original.experiment_id == experiment_id
        if original.retired_at:
            raise Refusal(RefusalKind.CONFLICT, SETUP_CHANGED, message="Choose an active unit.")
        changed = planned.get(original.id, {}) != {
            v.factor_id: (
                Decimal(v.value_numeric) if v.value_numeric is not None else None,
                v.value_categorical,
            )
            for v in target.values
        }
        bindings.append(
            {
                "run_id": str(run_id),
                "unit": {
                    "label": target.copy_label,
                    "sample_role": "treatment",
                    "block_label": original.block_label,
                    "whole_plot_label": original.whole_plot_label,
                    "replicate_kind": "unspecified" if changed else original.replicate_kind,
                    "replicate_group": None if changed else original.replicate_group,
                    "design_role": "unspecified"
                    if changed or original.design_role == "validation"
                    else original.design_role,
                    "note": original.note,
                },
                "planned": [item.model_dump(mode="json") for item in target.values],
            }
        )
    request = replace(ctx.request, body={"bindings": bindings})
    return bind_executions(db, replace(ctx, request=request), experiment_id)


def start_runs(db: Session, ctx: CommandContext, body: StartRuns) -> CommandResult:
    """Stage the entire batch and return the first draft as the receipt's entry point."""
    if body.experiment:
        design = body.experiment
        experiment = visible_experiment(db, ctx.workspace_id, design.id, lock=True)
        tag = versioned_etag("experiment", design.id, int(design.record_revision))
        assert_experiment_editable(experiment, tag)
        ctx = replace(ctx, request=replace(ctx.request, precondition=tag))
    reviewed = {ref: _reviewed(db, ctx, ref) for ref in body.sources()}
    conflicts = taken_names(db, ctx.workspace_id, {row.name for row in body.runs})
    if conflicts:
        raise Refusal(
            RefusalKind.CONFLICT,
            RUN_NAME_TAKEN,
            message=f"Already in use: {', '.join(sorted(conflicts))}. Choose different run names.",
        )
    ids = []
    for fields in body.runs:
        target = fields.assignment
        ref = (target.source if target else None) or body.source
        source, setup = (
            reviewed[ref]
            if ref
            else (
                None,
                SetupSnapshot(
                    fields=fields,
                    organism_code=None,
                    operation_mode=None,
                    timezone=None,
                    metrics=[],
                    design_conditions=[],
                    recipes={},
                ),
            )
        )
        metadata = fields.model_dump(
            mode="json", exclude={"name", "strain", "assignment"}, exclude_unset=True
        )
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
        run.vessel_id = (
            target.vessel_id if target else source.vessel_id if source is not None else None
        )
        if isinstance(source, RunTemplate):
            run.template_id = source.id
        db.flush()
        recipes = setup.recipes
        if target and fields.medium != setup.fields.medium:
            omit = _medium_recipes(setup)
            recipes = {key: recipe for key, recipe in recipes.items() if recipe.name not in omit}
        start_recipes(db, ctx, run, recipes)
        ids.append(run.id)
        stage_required_audit(
            db,
            ctx=ctx.audit,
            action=AuditAction.CREATE,
            target_type=TargetType.RUN,
            target_id=str(run.id),
            after={
                "source": ref.model_dump(mode="json") if ref else None,
                "name": run.name,
                "metadata": metadata,
                "organism_code": run.organism_code,
                "strain": run.strain,
                "operation_mode": run.operation_mode,
                "vessel_id": str(run.vessel_id) if run.vessel_id else None,
            },
            workspace_id=ctx.workspace_id,
        )
    bound = _bind_drafts(db, ctx, body, ids) if body.experiment else None
    revisions = bump_run_data_revisions(db, workspace_id=ctx.workspace_id, run_ids=ids)
    return CommandResult(
        201,
        "run",
        ids[0],
        next(r.data_revision for r in revisions if r.run_id == ids[0]),
        None,
        experiments=bound.experiments if bound else (),
    )
