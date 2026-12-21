"""Fresh planned follow-ups preserving selected planned values and version semantics."""

from typing import cast
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import JsonValue
from sqlalchemy import func, null, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Query, Session

from app.auth import workspace_not_found
from app.core.study_limits import PLANNING_LIMITS
from app.models.domain import (
    ConditionAssignment,
    Experiment,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    FactorDefinition,
    FactorDefinitionVersion,
)
from app.schemas.analysis_plans import AnalysisPlanV1
from app.services.analysis_plan_codings import validate_model_factors
from app.services.analysis_plan_documents import analysis_plan_document
from app.services.analysis_plans import (
    current_analysis_plan,
    ensure_analysis_plan,
)
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiment_context import encoded_context
from app.services.experiment_design import UNIT_FIELDS, _batch_error, _json_value
from app.services.experiment_membership import _visible_runs
from app.services.experiments import (
    assert_experiment_revision,
    check_references,
    experiment_command_result,
    record_experiment_change,
    visible_experiment,
)


def check_duplicate_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, body: dict[str, JsonValue]
) -> None:
    """Scope every requested source slot and optional owner before permission/replay."""
    visible_experiment(db, workspace_id, experiment_id)
    check_references(db, workspace_id, body)
    unit_ids = cast(list[str] | None, body.get("unit_ids"))
    role_overrides = cast(dict[str, str] | None, body.get("sample_role_overrides"))
    identifiers = set(unit_ids or []) | set(role_overrides or {})
    if identifiers:
        count = (
            db.query(func.count(ExperimentDesignUnit.id))
            .filter(
                ExperimentDesignUnit.workspace_id == workspace_id,
                ExperimentDesignUnit.experiment_id == experiment_id,
                ExperimentDesignUnit.id.in_(identifiers),
            )
            .scalar()
        )
        if count != len(identifiers):
            raise workspace_not_found()


def _bounded_rows[T](query: Query[T], maximum: int) -> list[T]:
    output = []
    while True:
        page_size = min(200, maximum + 1 - len(output))
        rows = query.offset(len(output)).limit(page_size).all()
        output.extend(rows)
        if len(output) > maximum:
            raise HTTPException(
                409, detail={"code": "experiment_capacity_exceeded", "limit": maximum}
            )
        if len(rows) < page_size:
            return output


def duplicate_experiment(db: Session, context: CommandContext, source_id: UUID) -> CommandResult:
    """Copy active selected planning rows with fresh IDs, never recorded observations."""
    body = context.request.body
    check_references(db, context.workspace_id, body, assigning=True)
    source = visible_experiment(db, context.workspace_id, source_id, lock=True)
    assert_experiment_revision(source, context.request.precondition)
    experiment_type = body.get("experiment_type") or source.experiment_type
    if experiment_type == "unknown":
        _batch_error("/experiment_type", "experiment_type_required")
    selected = body.get("unit_ids")
    if selected is not None and len(selected) != len(set(selected)):
        _batch_error("/unit_ids", "duplicate_unit")
    unit_query = db.query(ExperimentDesignUnit).filter(
        ExperimentDesignUnit.workspace_id == context.workspace_id,
        ExperimentDesignUnit.experiment_id == source_id,
        ExperimentDesignUnit.retired_at.is_(None),
    )
    if selected is not None:
        unit_query = unit_query.filter(ExperimentDesignUnit.id.in_(selected))
    units = _bounded_rows(
        unit_query.order_by(ExperimentDesignUnit.position, ExperimentDesignUnit.id),
        PLANNING_LIMITS["planned_units"],
    )
    if selected is not None and len(units) != len(selected):
        raise HTTPException(409, detail={"code": "unit_retired"})
    overrides = body["sample_role_overrides"]
    unit_keys = {str(row.id) for row in units}
    if not set(overrides) <= unit_keys:
        _batch_error("/sample_role_overrides", "unselected_unit")
    for row in units:
        if row.sample_role == "unclassified" and str(row.id) not in overrides:
            _batch_error(f"/sample_role_overrides/{row.id}", "sample_role_required")
        if row.sample_role != "unclassified" and str(row.id) in overrides:
            _batch_error(f"/sample_role_overrides/{row.id}", "sample_role_already_classified")
    factors = _bounded_rows(
        db.query(FactorDefinition)
        .filter(
            FactorDefinition.workspace_id == context.workspace_id,
            FactorDefinition.experiment_id == source_id,
            FactorDefinition.retired_at.is_(None),
        )
        .order_by(FactorDefinition.position, FactorDefinition.id),
        20,
    )
    conditions = _bounded_rows(
        db.query(ConditionAssignment)
        .filter(
            ConditionAssignment.workspace_id == context.workspace_id,
            ConditionAssignment.experiment_id == source_id,
            ConditionAssignment.unit_id.in_([row.id for row in units]),
            ConditionAssignment.factor_id.in_([row.id for row in factors]),
            ConditionAssignment.kind == "planned",
            ConditionAssignment.superseded_at.is_(None),
        )
        .order_by(ConditionAssignment.id),
        10000,
    )
    latest = (
        select(FactorDefinitionVersion.id)
        .where(FactorDefinitionVersion.factor_id.in_([row.id for row in factors]))
        .ext(distinct_on(FactorDefinitionVersion.factor_id))
        .order_by(FactorDefinitionVersion.factor_id, FactorDefinitionVersion.version.desc())
    )
    versions = _bounded_rows(
        db.query(FactorDefinitionVersion)
        .filter(
            or_(
                FactorDefinitionVersion.id.in_(latest),
                FactorDefinitionVersion.id.in_([row.factor_version_id for row in conditions]),
            )
        )
        .order_by(FactorDefinitionVersion.factor_id, FactorDefinitionVersion.version),
        10020,
    )
    references = []
    if body["copy_references"]:
        references = _bounded_rows(
            db.query(ExperimentReferenceRun)
            .filter(
                ExperimentReferenceRun.workspace_id == context.workspace_id,
                ExperimentReferenceRun.experiment_id == source_id,
                ExperimentReferenceRun.removed_at.is_(None),
            )
            .order_by(ExperimentReferenceRun.position, ExperimentReferenceRun.id),
            PLANNING_LIMITS["reference_runs"],
        )
        _visible_runs(db, context.workspace_id, {str(row.run_id) for row in references}, lock=True)
    experiment = Experiment(
        id=uuid4(),
        workspace_id=context.workspace_id,
        predecessor_id=source_id,
        name=body["name"],
        status="planned",
        record_revision=1,
        context_revision=1,
        experiment_type=experiment_type,
        objective=source.objective,
        description=source.description,
        program=source.program,
        owner_membership_id=body.get("owner_membership_id"),
    )
    change_id = uuid4()
    scope = {"workspace_id": context.workspace_id, "experiment_id": experiment.id}
    unit_map = {row.id: uuid4() for row in units}
    factor_map = {row.id: uuid4() for row in factors}
    version_map = {row.id: uuid4() for row in versions}
    copied_units = [
        ExperimentDesignUnit(
            id=unit_map[row.id],
            **scope,
            **{
                field: (
                    overrides.get(str(row.id), row.sample_role)
                    if field == "sample_role"
                    else getattr(row, field)
                )
                for field in UNIT_FIELDS
            },
        )
        for row in units
    ]
    copied_factors = [
        FactorDefinition(
            id=factor_map[row.id],
            **scope,
            name=row.name,
            position=row.position,
            kind=row.kind,
        )
        for row in factors
    ]
    copied_versions = []
    version_counts = {}
    for row in versions:
        version_counts[row.factor_id] = version_counts.get(row.factor_id, 0) + 1
        copied_versions.append(
            FactorDefinitionVersion(
                id=version_map[row.id],
                **scope,
                factor_id=factor_map[row.factor_id],
                version=version_counts[row.factor_id],
                name=row.name,
                kind=row.kind,
                unit_id=row.unit_id,
                dimensionless=row.dimensionless,
                levels=row.levels if row.levels is not None else null(),
                change_id=change_id,
            )
        )
    copied_conditions = [
        ConditionAssignment(
            id=uuid4(),
            **scope,
            unit_id=unit_map[row.unit_id],
            factor_id=factor_map[row.factor_id],
            factor_version_id=version_map[row.factor_version_id],
            kind="planned",
            value_numeric=row.value_numeric,
            value_categorical=row.value_categorical,
            actor_name=context.audit.actor_name,
            actor_principal_id=context.actor.id,
            change_id=change_id,
        )
        for row in conditions
    ]
    copied_references = [
        ExperimentReferenceRun(
            id=uuid4(),
            **scope,
            run_id=row.run_id,
            label=row.label,
            position=row.position,
            added_change_id=change_id,
        )
        for row in references
    ]
    db.add(experiment)
    db.flush()
    db.add_all(copied_units + copied_factors)
    db.flush()
    db.add_all(copied_versions)
    db.flush()
    db.add_all(copied_conditions + copied_references)
    db.flush()
    snapshot = {
        "name": experiment.name,
        "status": "planned",
        "predecessor_id": str(source_id),
        "objective": experiment.objective,
        "description": experiment.description,
        "program": experiment.program,
        "experiment_type": experiment.experiment_type,
        "owner_membership_id": _json_value(experiment.owner_membership_id),
        "source_record_revision": str(source.record_revision),
        "source_context_revision": str(source.context_revision),
    }
    for key, rows in (
        ("units", copied_units),
        ("factors", copied_factors),
        ("factor_versions", copied_versions),
        ("conditions", copied_conditions),
        ("references", copied_references),
    ):
        snapshot[key] = [
            {
                column.name: _json_value(getattr(row, column.name))
                for column in row.__table__.columns
            }
            for row in rows
        ]
    source_analysis_plan = current_analysis_plan(db, source)
    document = (
        analysis_plan_document(source_analysis_plan)
        if source_analysis_plan is not None
        else AnalysisPlanV1(schema_version=1)
    )
    selected_factors = document.model_factor_ids
    interaction = document.interaction_factor_ids
    if set(selected_factors + interaction) - factor_map.keys():
        selected_factors, interaction = [], []
    validate_model_factors(factor_map, document.effects_model, selected_factors, interaction)
    ensure_analysis_plan(
        db,
        experiment,
        context.request.operation,
        change_id=change_id,
        document=AnalysisPlanV1(
            schema_version=document.schema_version,
            primary_question=document.primary_question,
            effects_model=document.effects_model,
            model_factor_ids=[factor_map[item] for item in selected_factors],
            interaction_factor_ids=[factor_map[item] for item in interaction],
            factor_strata=[
                item.model_copy(update={"factor_id": factor_map[item.factor_id]})
                for item in document.factor_strata
                if item.factor_id in factor_map
            ],
            factor_codings=[
                item.model_copy(update={"factor_id": factor_map[item.factor_id]})
                for item in document.factor_codings
                if item.factor_id in factor_map
            ],
        ),
    )
    encoded_context(snapshot)
    record_experiment_change(db, context, experiment, None, snapshot, change_id=change_id)
    return experiment_command_result(experiment, status_code=201)
