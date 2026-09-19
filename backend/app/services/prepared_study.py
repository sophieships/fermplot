"""Read bounded detached study responses without evaluating or replaying observations."""

import json
import hashlib
import operator
from decimal import Decimal
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from pydantic import JsonValue, ValidationError
from sqlalchemy import Text, and_, case, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.http import NO_STORE
from app.models.domain import (
    ActivePilotCataloguePlan,
    AnalysisResult,
    ConditionAssignment,
    ExperimentDesignUnit,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    FactorDefinitionVersion,
    PilotCatalogueRegistration,
    ResponseJob,
    ResponseObjective,
    Run,
    ScientificInputManifest,
)
from app.schemas.prepared_study import (
    MATRIX_CONTROL_FIELDS,
    MatrixResponseSort,
    PreparedFactorColumn,
    PreparedTreatmentGroup,
    PreparedCell,
    PreparedCondition,
    PreparedEvidence,
    PreparedGroupCount,
    PreparedJob,
    PreparedResponse,
    PreparedRefresh,
    PreparedRun,
    PreparedSelection,
    PreparedSpec,
    PreparedStudy,
    PreparedTotals,
    PreparedUnit,
)
from app.schemas.retained_inputs import RetainedScalarResult
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.artifact_canonical import canonical_bytes
from app.services.experiments import visible_experiment
from app.services.scientific_catalog import read_catalog_epoch
from app.services.scientific_methods import IMPLEMENTATION_DIGEST, REASON_OUTCOME, Outcome
from app.services.retained_execution import RESOLVER_IMPLEMENTATION_DIGEST
from app.services.response_dependencies import (
    current_response_dependencies, matching_response_jobs,
)
from app.services.pilot_catalogue_plans import plan_admission_refusal

PREPARED_BYTES = 5 * 1024**2
HOME_LIMIT = 500


@dataclass(frozen=True)
class RetainedProjection:
    """Selected retained payload and correspondence fields for one current pointer."""

    pointer: ExperimentResponseResult
    scalar: JsonValue
    evidence: JsonValue
    manifest_run_id: str | None
    manifest_revision: str | None
    manifest_epoch: str | None
    manifest_plan: str | None
    manifest_resolver: str | None = None


def _refuse(code: str, status: int = 422):
    raise HTTPException(
        status, detail={"code": code}, headers=NO_STORE
    )


def _decimal(value):
    return None if value is None else format(value, "f")


def _budget(payload) -> int:
    size = len(payload.model_dump_json().encode())
    if size > PREPARED_BYTES:
        _refuse("prepared_payload_too_large", 413)
    return size


def _bounded_rows(db, statement):
    projected = statement.subquery()
    size = db.scalar(
        select(
            func.coalesce(
                func.sum(func.octet_length(cast(func.to_jsonb(projected.table_valued()), Text))), 0
            )
        ).select_from(projected)
    )
    if size > PREPARED_BYTES:
        _refuse("prepared_payload_too_large", 413)
    return db.execute(statement)


def _spec(row) -> PreparedSpec:
    return PreparedSpec(
        id=row.id,
        response_id=row.response_id,
        version=row.version,
        spec_digest=row.spec_digest,
        spec=ScientificSpecV1.model_validate_json(json.dumps(row.spec)),
    )


def _responses(db, workspace_id, experiment_id, selected):
    scope = (
        ExperimentResponseDefinition.workspace_id == workspace_id,
        ExperimentResponseDefinition.experiment_id == experiment_id,
        ExperimentResponseDefinition.retired_at.is_(None),
    )
    total = db.scalar(select(func.count()).select_from(ExperimentResponseDefinition).where(*scope))
    query = select(ExperimentResponseDefinition).where(*scope)
    if selected is not None:
        query = query.where(ExperimentResponseDefinition.id.in_(selected))
    definitions = db.scalars(
        query.order_by(
            ExperimentResponseDefinition.position, ExperimentResponseDefinition.id
        ).limit(12 if selected is not None else 4)
    ).all()
    if selected is not None:
        by_id = {row.id: row for row in definitions}
        if set(selected) != set(by_id):
            raise workspace_not_found("Response not found")
        definitions = [by_id[identity] for identity in selected]
    versions = db.scalars(
        select(ExperimentResponseSpecVersion)
        .where(
            ExperimentResponseSpecVersion.workspace_id == workspace_id,
            ExperimentResponseSpecVersion.experiment_id == experiment_id,
            ExperimentResponseSpecVersion.response_id.in_([row.id for row in definitions]),
        )
        .distinct(ExperimentResponseSpecVersion.response_id)
        .order_by(
            ExperimentResponseSpecVersion.response_id, ExperimentResponseSpecVersion.version.desc()
        )
    ).all()
    by_response = {row.response_id: _spec(row) for row in versions}
    responses = [
        PreparedResponse(
            id=row.id,
            label=row.label,
            position=row.position,
            objective=ResponseObjective(row.objective),
            target_value=_decimal(row.target_value),
            range_low=_decimal(row.range_low),
            range_high=_decimal(row.range_high),
            is_primary=row.is_primary,
            spec_version_id=by_response[row.id].id,
        )
        for row in definitions
    ]
    return total, responses, by_response


def _cohort(db, workspace_id, experiment_id, selection):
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
        raise workspace_not_found("Reference run not found")
    reference_ids = [row.run_id for row in references]
    unit = ExperimentDesignUnit
    query = (
        select(
            Run.id,
            Run.name,
            Run.data_revision,
            (Run.status == "archived").label("archived"),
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
            raise workspace_not_found("Run not found")
    return query, {row.run_id: row for row in references}


def _totals(db, query, workspace_id, experiment_id, response_total):
    cohort = query.subquery()
    columns = (cohort.c.membership, cohort.c.archived, cohort.c.sample_role, cohort.c.block_label)
    groups = [
        PreparedGroupCount(**dict(row))
        for row in _bounded_rows(
            db,
            select(*columns, func.count().label("count"))
            .group_by(*columns)
            .order_by(
                cohort.c.membership, cohort.c.archived, cohort.c.sample_role, cohort.c.block_label
            ),
        ).mappings()
    ]
    home = sum(group.count for group in groups if group.membership == "home")
    references = sum(group.count for group in groups if group.membership == "reference")
    unexecuted = db.scalar(
        select(func.count())
        .select_from(ExperimentDesignUnit)
        .where(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
            ExperimentDesignUnit.retired_at.is_(None),
            ExperimentDesignUnit.current_run_id.is_(None),
        )
    )
    return PreparedTotals(
        home_runs=home,
        references=references,
        runs=home + references,
        active_responses=response_total,
        unexecuted_units=unexecuted,
        groups=groups,
    )


def _conditions(db, workspace_id, experiment_id, unit_ids):
    assignment, version = ConditionAssignment, FactorDefinitionVersion
    query = (
        select(
            assignment.id,
            assignment.unit_id,
            assignment.factor_id,
            assignment.factor_version_id,
            version.name.label("factor_name"),
            assignment.kind,
            assignment.value_numeric,
            assignment.value_categorical,
            version.unit_id.label("output_unit_id"),
            version.dimensionless,
            assignment.provenance,
            assignment.reason,
        )
        .join(version, version.id == assignment.factor_version_id)
        .where(
            assignment.workspace_id == workspace_id,
            assignment.experiment_id == experiment_id,
            assignment.unit_id.in_(unit_ids),
            assignment.superseded_at.is_(None),
        )
        .order_by(assignment.unit_id, assignment.factor_id, assignment.kind, assignment.id)
    )
    grouped, size = {}, 0
    for row in _bounded_rows(db, query).mappings():
        payload = PreparedCondition(
            id=row["id"],
            factor_id=row["factor_id"],
            factor_version_id=row["factor_version_id"],
            factor_name=row["factor_name"],
            kind=row["kind"],
            value_numeric=_decimal(row["value_numeric"]),
            value_categorical=row["value_categorical"],
            unit_id=row["output_unit_id"],
            dimensionless=row["dimensionless"],
            provenance=row["provenance"],
            reason=row["reason"],
        )
        size += _budget(payload)
        if size > PREPARED_BYTES:
            _refuse("prepared_payload_too_large", 413)
        grouped.setdefault(row["unit_id"], []).append(payload)
    return grouped


def _project(context, key, fields):
    return func.jsonb_build_object(
        *[item for field in fields for item in (field, context[key][field])]
    )


def _retained(db, workspace_id, experiment_id, run_ids, response_ids):
    pointer, manifest = ExperimentResponseResult, ScientificInputManifest
    context = manifest.context
    output_unit = func.jsonb_path_query_first(
        context,
        cast("$.units[*] ? (@.id == $unit)", JSONPATH),
        func.jsonb_build_object("unit", context["spec"]["output"]["unit_id"]),
    )
    acquisition = case(
        (
            context["acquisition"]["id"].astext.is_not(None),
            _project(
                context,
                "acquisition",
                (
                    "id",
                    "source_kind",
                    "instrument_label",
                    "channel_label",
                    "technical_replicate_label",
                ),
            ),
        ),
        else_=None,
    )
    evidence = func.jsonb_build_object(
        "output",
        context["spec"]["output"],
        "output_unit",
        output_unit,
        "acquisition",
        acquisition,
        "metric_id",
        context["metric"]["id"],
        "metric_name",
        context["metric"]["name"],
        "window",
        _project(
            context,
            "window",
            ("kind", "instance_id", "start_hours", "end_hours", "event_hours",
             "reason", "evidence"),
        ),
        "selected_count",
        context["selected_count"],
        "resolver_exclusions",
        context["resolver_exclusions"],
        "rate",
        context["rate"],
    )
    query = (
        select(
            pointer,
            AnalysisResult.scalar_outputs.label("scalar"),
            evidence.label("evidence"),
            context["run_id"].astext.label("manifest_run_id"),
            context["run_revision"].astext.label("manifest_revision"),
            context["catalogue_epoch"].astext.label("manifest_epoch"),
            context["plan"]["plan_digest"].astext.label("manifest_plan"),
            context["resolver_implementation_digest"].astext.label("manifest_resolver"),
        )
        .outerjoin(
            AnalysisResult,
            and_(
                AnalysisResult.id == pointer.analysis_result_id,
                AnalysisResult.analysis_run_id == pointer.analysis_run_id,
            ),
        )
        .outerjoin(
            manifest,
            and_(
                manifest.id == pointer.input_manifest_id,
                manifest.workspace_id == workspace_id,
                manifest.run_id == pointer.run_id,
            ),
        )
        .where(
            pointer.workspace_id == workspace_id,
            pointer.experiment_id == experiment_id,
            pointer.run_id.in_(run_ids),
            pointer.response_id.in_(response_ids),
        )
    )
    return {
        (
            row.ExperimentResponseResult.run_id,
            row.ExperimentResponseResult.response_id,
        ): RetainedProjection(
            pointer=row.ExperimentResponseResult,
            scalar=row.scalar,
            evidence=row.evidence,
            manifest_run_id=row.manifest_run_id,
            manifest_revision=row.manifest_revision,
            manifest_epoch=row.manifest_epoch,
            manifest_plan=row.manifest_plan,
            manifest_resolver=row.manifest_resolver,
        )
        for row in _bounded_rows(db, query)
    }


def _jobs(db, workspace_id, experiment_id, run_ids, response_ids):
    job = ResponseJob
    query = (
        select(
            job.run_id,
            job.response_id,
            job.id,
            job.spec_version_id,
            job.state,
            job.failure_code,
            job.control_revision,
            job.created_at,
        )
        .where(
            job.workspace_id == workspace_id,
            job.experiment_id == experiment_id,
            job.run_id.in_(run_ids),
            job.response_id.in_(response_ids),
        )
        .distinct(job.run_id, job.response_id)
        .order_by(job.run_id, job.response_id, job.admission_order.desc(), job.id.desc())
    )
    return {
        (row.run_id, row.response_id): PreparedJob(
            id=row.id,
            spec_version_id=row.spec_version_id,
            state=row.state,
            failure_code=row.failure_code,
            control_revision=str(row.control_revision),
            created_at=row.created_at,
        )
        for row in db.execute(query)
    }


def prepared_cell(
    response: PreparedResponse,
    active_spec: PreparedSpec,
    consumed_spec: PreparedSpec | None,
    run_revision: int,
    epoch: int,
    plan_id: UUID | None,
    plan_digest: str | None,
    retained: RetainedProjection | None,
    job: PreparedJob | None,
) -> PreparedCell:
    """Classify stored evidence without conflating scientific outcome and job failure."""
    if retained is None:
        return PreparedCell(response_id=response.id, freshness="uncomputed", latest_job=job,
                            resolver_implementation_digest=None, refresh=None)
    pointer = retained.pointer
    identities = dict(
        response_id=response.id,
        spec_version_id=pointer.spec_version_id,
        analysis_run_id=pointer.analysis_run_id,
        analysis_result_id=pointer.analysis_result_id,
        input_manifest_id=pointer.input_manifest_id,
        method=pointer.method,
        implementation_digest=pointer.implementation_digest,
        resolver_implementation_digest=retained.manifest_resolver,
        refresh=None,
        run_data_revision=str(pointer.run_data_revision),
        catalogue_epoch=str(pointer.catalogue_epoch),
        plan_registration_id=pointer.plan_registration_id,
        plan_digest=pointer.plan_digest,
        latest_job=job,
    )
    reasons = []
    if pointer.spec_version_id != active_spec.id or pointer.spec_version != active_spec.version:
        reasons.append("spec_changed")
    if (
        pointer.method != active_spec.spec.calculation.method
        or pointer.implementation_digest != IMPLEMENTATION_DIGEST
    ):
        reasons.append("method_changed")
    if retained.manifest_resolver != RESOLVER_IMPLEMENTATION_DIGEST:
        reasons.append("resolver_changed")
    if pointer.run_data_revision != run_revision:
        reasons.append("run_changed")
    if pointer.catalogue_epoch != epoch:
        reasons.append("catalogue_changed")
    if pointer.plan_registration_id != plan_id or pointer.plan_digest != plan_digest:
        reasons.append("plan_changed")
    try:
        scalar = RetainedScalarResult.model_validate_json(json.dumps(retained.scalar))
        evidence = PreparedEvidence.model_validate_json(json.dumps(retained.evidence))
        if (
            scalar.run_id != pointer.run_id
            or scalar.method != pointer.method
            or scalar.implementation_digest != pointer.implementation_digest
            or (scalar.outcome == Outcome.VALUE) != (scalar.value is not None)
            or (scalar.outcome == Outcome.VALUE) != (scalar.reason is None)
            or (scalar.reason is not None and REASON_OUTCOME[scalar.reason] != scalar.outcome)
            or consumed_spec is None
            or consumed_spec.response_id != response.id
            or consumed_spec.spec.calculation.method != pointer.method
            or evidence.output != consumed_spec.spec.output
            or evidence.metric_id != consumed_spec.spec.input.metric_id
            or (consumed_spec.spec.calculation.method == "rate:v1" and (
                evidence.rate is None
                or evidence.rate.approval.input_basis
                != consumed_spec.spec.calculation.parameters.input_basis
                or evidence.rate.approval.fit != consumed_spec.spec.calculation.parameters.fit
                or evidence.rate.relation.output_unit_id != evidence.output.unit_id
            ))
            or (
                evidence.output_unit is not None
                and evidence.output_unit.id != evidence.output.unit_id
            )
            or (not evidence.output.dimensionless and evidence.output_unit is None)
            or retained.manifest_run_id != str(pointer.run_id)
            or retained.manifest_revision != str(pointer.run_data_revision)
            or retained.manifest_epoch != str(pointer.catalogue_epoch)
            or retained.manifest_plan != pointer.plan_digest
            or sum(scalar.accounting.model_dump().values())
            + sum(evidence.resolver_exclusions.values())
            != evidence.selected_count
        ):
            raise ValueError("Retained scalar correspondence is invalid")
    except (ValidationError, ValueError, TypeError):
        return PreparedCell(
            **identities,
            freshness="unavailable",
            freshness_reasons=reasons,
            unavailable_reason="retained_payload_unavailable",
        )
    return PreparedCell(
        **identities,
        freshness="stale" if reasons else "current",
        freshness_reasons=reasons,
        scalar=scalar,
        evidence=evidence,
    )


def current_value(cell: PreparedCell) -> float | None:
    """Return only a current finite scalar for presentation ordering or eligibility."""
    if (
        cell.freshness == "current"
        and cell.scalar is not None
        and cell.scalar.outcome == Outcome.VALUE
    ):
        return cell.scalar.value
    return None


def _condition(row: PreparedRun, version_id: UUID, kind: str | None):
    if row.unit is not None:
        return next((item for item in row.unit.conditions
                     if item.factor_version_id == version_id and item.kind == kind), None)
    return None


def _column_value(row: PreparedRun, selector, selection: PreparedSelection):
    if selector.kind == "factor":
        condition = _condition(row, selector.factor_version_id, selection.condition_kind)
        if condition is None:
            return None
        return (Decimal(condition.value_numeric) if condition.value_numeric is not None
                else condition.value_categorical)
    if selector.kind == "response":
        cell = next(item for item in row.cells if item.response_id == selector.response_id)
        value = current_value(cell)
        return Decimal(str(value)) if value is not None else None
    if selector.kind == "run_name":
        return row.name
    if row.unit is None:
        return None
    return row.unit.sample_role if selector.kind == "sample_role" else row.unit.block_label


def order_runs(rows: list[PreparedRun], selection: PreparedSelection) -> list[PreparedRun]:
    """Order one typed column with nulls last and ascending UUID ties in either direction."""
    selector = selection.sort
    if selector is None and selection.sort_response_id is not None:
        selector = MatrixResponseSort(kind="response", response_id=selection.sort_response_id,
                                      direction=selection.direction)
    if selector is not None:
        ordered = sorted(rows, key=lambda row: row.id)
        valued = [(row, _column_value(row, selector, selection)) for row in ordered]
        present = [(row, value) for row, value in valued if value is not None]
        present.sort(key=lambda item: item[1], reverse=selector.direction == "desc")
        return [row for row, _ in present] + [row for row, value in valued if value is None]
    if selection.run_ids is not None and selection.group_by is None:
        positions = {identity: index for index, identity in enumerate(selection.run_ids)}
        return sorted(rows, key=lambda row: positions[row.id])
    return sorted(rows, key=lambda row: row.id)


def _factor_columns(rows, selection):
    versions = {}
    if selection.condition_kind is not None:
        for row in rows:
            for condition in row.unit.conditions if row.unit else []:
                if condition.kind == selection.condition_kind:
                    versions[condition.factor_version_id] = PreparedFactorColumn(
                        factor_id=condition.factor_id,
                        factor_version_id=condition.factor_version_id,
                        factor_name=condition.factor_name,
                        kind="numeric" if condition.value_numeric is not None else "categorical",
                        unit_id=condition.unit_id, dimensionless=condition.dimensionless,
                    )
    identities = selection.factor_version_ids
    if identities is None:
        identities = sorted(versions, key=lambda identity: (versions[identity].factor_id, identity))
    if not set(identities) <= versions.keys():
        raise workspace_not_found("Factor version not found")
    return [versions[identity] for identity in identities]


def _validate_columns(selection, columns, responses):
    factor_ids = {column.factor_version_id: column for column in columns}
    response_ids = {response.id for response in responses}
    for operation, selector in (("sort", selection.sort), ("filter", selection.value_filter)):
        if selector is None:
            continue
        if selector.kind == "factor":
            column = factor_ids.get(selector.factor_version_id)
            if column is None:
                _refuse(f"matrix_{operation}_factor_not_selected")
            if operation == "filter" and column.kind != "numeric":
                _refuse("matrix_filter_factor_not_numeric")
        if selector.kind == "response" and selector.response_id not in response_ids:
            _refuse(f"matrix_{operation}_response_not_selected")
    if selection.sort_response_id is not None and selection.sort_response_id not in response_ids:
        _refuse("matrix_sort_response_not_selected")


def _decimal_identity(value: str):
    number = Decimal(value)
    if number.is_zero():
        return [0, "0", 0]
    sign, digits, exponent = number.as_tuple()
    coefficient = "".join(str(digit) for digit in digits)
    shortened = coefficient.rstrip("0")
    return [sign, shortened, exponent + len(coefficient) - len(shortened)]


def _treatment_id(row, source, factor_universe):
    assignments = [item for item in row.unit.conditions if item.kind == source] if row.unit else []
    if (not assignments or {item.factor_id for item in assignments} != factor_universe):
        key = {"condition_kind": source, "individual_run_id": str(row.id)}
    else:
        key = {
            "condition_kind": source, "membership": row.membership,
            "sample_role": row.unit.sample_role, "design_role": row.unit.design_role,
            "block_label": row.unit.block_label, "replicate_group": row.unit.replicate_group,
            "assignments": [{
                "factor_id": str(item.factor_id), "factor_version_id": str(item.factor_version_id),
                "value_numeric": (_decimal_identity(item.value_numeric)
                                  if item.value_numeric is not None else None),
                "value_categorical": item.value_categorical,
                "unit_id": str(item.unit_id) if item.unit_id is not None else None,
                "dimensionless": item.dimensionless,
            } for item in sorted(assignments,
                                 key=lambda item: (item.factor_id, item.factor_version_id))],
        }
    return hashlib.sha256(canonical_bytes(key)).hexdigest()


def project_matrix(study: PreparedStudy) -> PreparedStudy:
    """Filter, sort and group the complete original cohort without changing its totals."""
    _budget(study)
    selection = study.selection.model_copy(update={
        field: getattr(study.selection, field) for field in MATRIX_CONTROL_FIELDS
    })
    transformed = (selection.sort is not None or selection.sort_response_id is not None
                   or selection.value_filter is not None or selection.group_by is not None
                   or selection.condition_kind is not None
                   or selection.factor_version_ids is not None)
    if study.over_capacity and transformed:
        _refuse("prepared_cohort_over_capacity", 409)
    columns = _factor_columns(study.rows, selection)
    _validate_columns(selection, columns, study.responses)
    if selection.condition_kind is not None:
        selection = selection.model_copy(update={
            "factor_version_ids": [column.factor_version_id for column in columns],
        })
    rows = study.rows
    _budget(study.model_copy(update={
        "selection": selection, "factor_columns": columns,
        "filtered_runs": len(rows) if study.cohort_complete else None,
        "treatment_groups": [],
    }))
    predicate = selection.value_filter
    if predicate is not None:
        compare = {"lt": operator.lt, "lte": operator.le, "eq": operator.eq,
                   "gte": operator.ge, "gt": operator.gt}[predicate.operator]
        threshold = Decimal(predicate.value)
        rows = [row for row in rows
                if (value := _column_value(row, predicate, selection)) is not None
                and compare(value, threshold)]
    rows = order_runs(rows, selection)
    groups = []
    if selection.group_by is not None:
        universe = {item.factor_id for row in study.rows if row.unit is not None
                    for item in row.unit.conditions if item.kind == selection.condition_kind}
        members = {}
        for row in rows:
            identity = _treatment_id(row, selection.condition_kind, universe)
            members.setdefault(identity, []).append(row)
        rows = [row for group in members.values() for row in group]
        groups = [PreparedTreatmentGroup(
            id=identity, run_ids=[row.id for row in group], total_runs=len(group),
            first_member_index=0, visible_runs=len(group),
            continued_before=False, continued_after=False,
        ) for identity, group in members.items()]
    result = study.model_copy(update={
        "selection": selection, "rows": rows, "resolved_run_ids": [row.id for row in rows],
        "factor_columns": columns, "filtered_runs": len(rows) if study.cohort_complete else None,
        "treatment_groups": groups,
    })
    _budget(result)
    return result


def page_matrix(study: PreparedStudy) -> PreparedStudy:
    """Slice actual runs and carry treatment continuation metadata into the page."""
    if not study.cohort_complete:
        return study
    start = study.selection.offset
    rows = study.rows[start:start + study.selection.limit]
    visible = {row.id for row in rows}
    groups = []
    for group in study.treatment_groups:
        identities = [identity for identity in group.run_ids if identity in visible]
        if not identities:
            continue
        first = group.run_ids.index(identities[0])
        groups.append(group.model_copy(update={
            "run_ids": identities, "first_member_index": first, "visible_runs": len(identities),
            "continued_before": first > 0,
            "continued_after": first + len(identities) < group.total_runs,
        }))
    return study.model_copy(update={"rows": rows, "treatment_groups": groups})



def _refresh_dependencies(
    workspace_id, experiment, runs, responses, specs, epoch, plan, references,
):
    if (experiment.status not in {"planned", "active"} or plan is None
            or plan.catalogue_epoch != epoch):
        return {}
    result = {}
    for response in responses:
        spec = specs[response.id]
        if plan_admission_refusal(
            plan.plan, spec=spec.spec,
        ) is not None:
            continue
        for run in runs:
            reference = references.get(run["id"]) if run["membership"] == "reference" else None
            if run["archived"] or (reference is not None and reference.removed_at is not None):
                continue
            result[run["id"], response.id] = current_response_dependencies(
                workspace_id=workspace_id, experiment_id=experiment.id, run_id=run["id"],
                response_id=response.id, spec_version_id=spec.id, spec_digest=spec.spec_digest,
                method=spec.spec.calculation.method, run_data_revision=run["data_revision"],
                catalogue_epoch=epoch, plan_registration_id=plan.id, plan_digest=plan.plan_digest,
            )
    return result


def prepare_study(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
    *,
    require_complete: bool = True,
) -> PreparedStudy:
    """Read a complete supported cohort, or an explicitly incomplete bounded legacy page.

    The caller owns a scientific read-only snapshot, or the completion command's fenced
    transaction. Complete operations never silently accept a truncated cohort.
    """
    experiment = visible_experiment(db, workspace_id, experiment_id)
    total_responses, responses, active_specs = _responses(
        db, workspace_id, experiment_id, selection.response_ids
    )
    response_ids = [response.id for response in responses]
    if selection.sort_response_id is not None and selection.sort_response_id not in response_ids:
        _refuse("matrix_sort_response_not_selected")
    epoch = read_catalog_epoch(db)
    plan = db.execute(
        select(PilotCatalogueRegistration.id, PilotCatalogueRegistration.plan_digest,
               PilotCatalogueRegistration.catalogue_epoch, PilotCatalogueRegistration.plan)
        .join(
            ActivePilotCataloguePlan,
            ActivePilotCataloguePlan.registration_id == PilotCatalogueRegistration.id,
        )
        .where(ActivePilotCataloguePlan.id == 1)
    ).first()
    plan_id, plan_digest = (plan.id, plan.plan_digest) if plan is not None else (None, None)
    query, references = _cohort(db, workspace_id, experiment_id, selection)
    totals = _totals(db, query, workspace_id, experiment_id, total_responses)
    over_capacity = totals.home_runs > HOME_LIMIT
    if over_capacity and (require_complete or selection.sort_response_id is not None
                          or selection.sort is not None or selection.value_filter is not None
                          or selection.group_by is not None or selection.condition_kind is not None
                          or selection.factor_version_ids is not None):
        _refuse("prepared_cohort_over_capacity", 409)
    if over_capacity:
        query = query.order_by(Run.id).offset(selection.offset).limit(selection.limit)
    else:
        query = query.order_by(Run.id).limit(HOME_LIMIT + 12)
    run_rows = db.execute(query).mappings().all()
    run_ids = [row["id"] for row in run_rows]
    conditions = _conditions(
        db,
        workspace_id,
        experiment_id,
        [row["unit_id"] for row in run_rows if row["unit_id"] is not None],
    )
    retained = _retained(db, workspace_id, experiment_id, run_ids, response_ids)
    jobs = _jobs(db, workspace_id, experiment_id, run_ids, response_ids)
    dependencies = _refresh_dependencies(
        workspace_id, experiment, run_rows, responses, active_specs, epoch, plan, references,
    )
    refresh_jobs = matching_response_jobs(db, workspace_id, experiment_id,
                                         [identity.digest for identity in dependencies.values()])
    specs = {spec.id: spec for spec in active_specs.values()}
    old_ids = {row.pointer.spec_version_id for row in retained.values()} - specs.keys()
    for version in _bounded_rows(
        db,
        select(ExperimentResponseSpecVersion).where(
            ExperimentResponseSpecVersion.workspace_id == workspace_id,
            ExperimentResponseSpecVersion.experiment_id == experiment_id,
            ExperimentResponseSpecVersion.id.in_(old_ids),
        ),
    ).scalars():
        specs[version.id] = _spec(version)
    rows, size = [], 0
    for row in run_rows:
        unit = None
        if row["unit_id"] is not None:
            unit = PreparedUnit(
                id=row["unit_id"],
                conditions=conditions.get(row["unit_id"], []),
                **{
                    key: row[key]
                    for key in (
                        "label",
                        "position",
                        "sample_role",
                        "design_role",
                        "block_label",
                        "replicate_group",
                        "replicate_kind",
                        "placement",
                    )
                },
            )
        cells = []
        for response in responses:
            found = retained.get((row["id"], response.id))
            consumed = specs.get(found.pointer.spec_version_id) if found else None
            cell = prepared_cell(
                response, active_specs[response.id], consumed, row["data_revision"], epoch,
                plan_id, plan_digest, found, jobs.get((row["id"], response.id)),
            )
            identity = dependencies.get((row["id"], response.id))
            if identity is not None:
                matching = refresh_jobs.get(identity.digest)
                status = "current" if cell.freshness == "current" else (
                    matching.state if matching is not None and matching.state != "succeeded"
                    else "needed"
                )
                cell = cell.model_copy(update={"refresh": PreparedRefresh(
                    dependency_digest=identity.digest, status=status,
                    job_id=matching.id if matching is not None else None,
                )})
            cells.append(cell)
        reference = references.get(row["id"]) if row["membership"] == "reference" else None
        prepared = PreparedRun(
            id=row["id"],
            name=row["name"],
            data_revision=str(row["data_revision"]),
            archived=row["archived"],
            membership=row["membership"],
            unit=unit,
            cells=cells,
            reference_label=reference.label if reference else None,
            reference_removed_at=reference.removed_at if reference else None,
        )
        size += _budget(prepared)
        if size > PREPARED_BYTES:
            _refuse("prepared_payload_too_large", 413)
        rows.append(prepared)
    result = PreparedStudy(
        experiment_id=experiment.id,
        experiment_name=experiment.name,
        record_revision=str(experiment.record_revision),
        context_revision=str(experiment.context_revision),
        catalogue_epoch=str(epoch),
        active_plan_id=plan_id,
        active_plan_digest=plan_digest,
        selection=selection,
        resolved_run_ids=[row.id for row in rows],
        cohort_complete=not over_capacity,
        over_capacity=over_capacity,
        totals=totals,
        responses=responses,
        specs=sorted(specs.values(), key=lambda spec: (spec.response_id, spec.version)),
        rows=rows,
    )
    return project_matrix(result)


def read_study_matrix(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
) -> PreparedStudy:
    """Return a bounded matrix page with complete scope identities and totals."""
    prepared = prepare_study(db, workspace_id, experiment_id, selection, require_complete=False)
    return page_matrix(prepared)
