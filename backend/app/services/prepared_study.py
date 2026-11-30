"""Read bounded detached study responses without evaluating or replaying observations."""

import json
import operator
from collections.abc import Sequence, Set
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from typing import cast as type_cast
from uuid import UUID

from pydantic import BaseModel, JsonValue, ValidationError
from sqlalchemy import Result, Select, Text, and_, case, cast, func, select
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.orm import InstrumentedAttribute, Session
from sqlalchemy.sql.functions import Function

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.response_job_status import ResponseFailureCode
from app.core.response_objective import ResponseObjective
from app.core.study_limits import PLANNING_LIMITS, PREPARED_BYTES, RESPONSE_DEFINITIONS
from app.kernel.refusals import RefusalKind
from app.models.domain import (
    AnalysisResult,
    ConditionAssignment,
    ExperimentDesignUnit,
    ExperimentResponseDefinition,
    ExperimentResponseResult,
    ExperimentResponseSpecVersion,
    FactorDefinitionVersion,
    Job,
    ResponseJob,
    Run,
    ScientificInputManifest,
)
from app.schemas.experiment_design import ConditionKindInput
from app.schemas.prepared_study import (
    MATRIX_CONTROL_FIELDS,
    MatrixResponseSort,
    MatrixSort,
    MatrixValueFilter,
    PreparedCell,
    PreparedCondition,
    PreparedEvidence,
    PreparedFactorColumn,
    PreparedGroupCount,
    PreparedJob,
    PreparedRefresh,
    PreparedResponse,
    PreparedRun,
    PreparedSelection,
    PreparedSpec,
    PreparedStudy,
    PreparedTotals,
    PreparedTreatmentGroup,
    PreparedUnit,
)
from app.schemas.rate_interval import rate_interval
from app.schemas.retained_inputs import RetainedScalarResult
from app.schemas.scientific_specs import ScientificSpecV1
from app.services.cohort import resolve_cohort
from app.services.experiment_refusals import ExperimentRefused
from app.services.experiment_responses import latest_spec_versions
from app.services.experiments import visible_experiment
from app.services.response_dependencies import (
    CurrentCellInputs,
    consumed_dependencies,
    matching_response_jobs,
    prepared_refresh_dependencies,
    prepared_refresh_plan,
    stale_reasons,
)
from app.services.scientific_catalog import read_catalog_epoch
from app.services.scientific_methods import REASON_OUTCOME, Outcome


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


def _decimal(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _budget(payload: BaseModel) -> int:
    size = len(payload.model_dump_json().encode())
    if size > PREPARED_BYTES:
        raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE)
    return size


def _bounded_rows[Columns: tuple[object, ...]](
    db: Session,
    statement: Select[Columns],
) -> Result[Columns]:
    projected = statement.subquery()
    size = db.execute(
        select(
            func.coalesce(
                func.sum(func.octet_length(cast(func.to_jsonb(projected.table_valued()), Text))), 0
            )
        ).select_from(projected)
    ).scalar_one()
    if size > PREPARED_BYTES:
        raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE)
    return db.execute(statement)


def _spec(row: ExperimentResponseSpecVersion) -> PreparedSpec:
    return PreparedSpec(
        id=row.id,
        response_id=row.response_id,
        version=row.version,
        spec_digest=row.spec_digest,
        spec=ScientificSpecV1.model_validate_json(json.dumps(row.spec)),
    )


def _responses(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selected: Sequence[UUID] | None,
) -> tuple[int, list[PreparedResponse], dict[UUID, PreparedSpec]]:
    scope = (
        ExperimentResponseDefinition.workspace_id == workspace_id,
        ExperimentResponseDefinition.experiment_id == experiment_id,
        ExperimentResponseDefinition.retired_at.is_(None),
    )
    total = db.execute(
        select(func.count()).select_from(ExperimentResponseDefinition).where(*scope)
    ).scalar_one()
    query = select(ExperimentResponseDefinition).where(*scope)
    if selected is not None:
        query = query.where(ExperimentResponseDefinition.id.in_(selected))
    definitions = db.scalars(
        query.order_by(
            ExperimentResponseDefinition.position, ExperimentResponseDefinition.id
        ).limit(RESPONSE_DEFINITIONS if selected is not None else 4)
    ).all()
    if selected is not None:
        by_id = {row.id: row for row in definitions}
        if set(selected) != set(by_id):
            raise ExperimentRefused("not_found", RefusalKind.NOT_FOUND)
        definitions = [by_id[identity] for identity in selected]
    versions = db.scalars(
        latest_spec_versions([row.id for row in definitions]).where(
            ExperimentResponseSpecVersion.workspace_id == workspace_id,
            ExperimentResponseSpecVersion.experiment_id == experiment_id,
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


def _totals[Columns: tuple[object, ...]](
    db: Session,
    query: Select[Columns],
    workspace_id: UUID,
    experiment_id: UUID,
    response_total: int,
) -> PreparedTotals:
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
    unexecuted = db.execute(
        select(func.count())
        .select_from(ExperimentDesignUnit)
        .where(
            ExperimentDesignUnit.workspace_id == workspace_id,
            ExperimentDesignUnit.experiment_id == experiment_id,
            ExperimentDesignUnit.retired_at.is_(None),
            ExperimentDesignUnit.current_run_id.is_(None),
        )
    ).scalar_one()
    return PreparedTotals(
        home_runs=home,
        references=references,
        runs=home + references,
        active_responses=response_total,
        unexecuted_units=unexecuted,
        groups=groups,
    )


def _conditions(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    unit_ids: Sequence[UUID],
) -> dict[UUID, list[PreparedCondition]]:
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
            raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE)
        grouped.setdefault(row["unit_id"], []).append(payload)
    return grouped


def _project(
    context: InstrumentedAttribute[JsonValue],
    key: str,
    fields: Sequence[str],
) -> Function[JsonValue]:
    return func.jsonb_build_object(
        *[item for field in fields for item in (field, context[key][field])]
    )


def _retained(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    run_ids: Sequence[UUID],
    response_ids: Sequence[UUID],
) -> dict[tuple[UUID, UUID], RetainedProjection]:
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
            (
                "kind",
                "instance_id",
                "start_hours",
                "end_hours",
                "event_hours",
                "reason",
                "evidence",
            ),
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


def _jobs(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    run_ids: Sequence[UUID],
    response_ids: Sequence[UUID],
) -> dict[tuple[UUID, UUID], PreparedJob]:
    job = ResponseJob
    query = (
        select(
            job.run_id,
            job.response_id,
            job.id,
            job.spec_version_id,
            Job.state,
            Job.error_code.label("failure_code"),
            Job.control_revision,
            job.created_at,
        )
        .join(Job, Job.id == job.id)
        .where(
            job.workspace_id == workspace_id,
            job.experiment_id == experiment_id,
            job.run_id.in_(run_ids),
            job.response_id.in_(response_ids),
        )
        .distinct(job.run_id, job.response_id)
        .order_by(job.run_id, job.response_id, Job.enqueue_order.desc(), job.id.desc())
    )
    return {
        (row.run_id, row.response_id): PreparedJob(
            id=row.id,
            spec_version_id=row.spec_version_id,
            state=row.state,
            failure_code=(
                ResponseFailureCode(row.failure_code) if row.failure_code is not None else None
            ),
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
        return PreparedCell(
            response_id=response.id,
            freshness="uncomputed",
            latest_job=job,
            resolver_implementation_digest=None,
            refresh=None,
        )
    pointer = retained.pointer
    identities: dict[str, Any] = dict(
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
    reasons = stale_reasons(
        consumed_dependencies(pointer, retained.manifest_resolver),
        CurrentCellInputs(
            spec_version_id=active_spec.id,
            spec_version=active_spec.version,
            method=active_spec.spec.calculation.method,
            run_data_revision=run_revision,
            catalogue_epoch=epoch,
            plan_registration_id=plan_id,
            plan_digest=plan_digest,
        ),
    )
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
            or (
                consumed_spec.spec.calculation.method == "rate:v1"
                and (
                    evidence.rate is None
                    or evidence.rate.approval.input_basis
                    != consumed_spec.spec.calculation.parameters.input_basis
                    or evidence.rate.approval.fit != consumed_spec.spec.calculation.parameters.fit
                    or evidence.rate.relation.output_unit_id != evidence.output.unit_id
                )
            )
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
        rate_interval=rate_interval(scalar),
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


def _condition(
    row: PreparedRun,
    version_id: UUID,
    kind: ConditionKindInput | None,
) -> PreparedCondition | None:
    if row.unit is not None:
        return next(
            (
                item
                for item in row.unit.conditions
                if item.factor_version_id == version_id and item.kind == kind
            ),
            None,
        )
    return None


def _column_value(
    row: PreparedRun,
    selector: MatrixSort | MatrixValueFilter,
    selection: PreparedSelection,
) -> Decimal | str | None:
    if selector.kind == "factor":
        condition = _condition(row, selector.factor_version_id, selection.condition_kind)
        if condition is None:
            return None
        return (
            Decimal(condition.value_numeric)
            if condition.value_numeric is not None
            else condition.value_categorical
        )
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
        selector = MatrixResponseSort(
            kind="response", response_id=selection.sort_response_id, direction=selection.direction
        )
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


def _factor_columns(
    rows: Sequence[PreparedRun],
    selection: PreparedSelection,
) -> list[PreparedFactorColumn]:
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
                        unit_id=condition.unit_id,
                        dimensionless=condition.dimensionless,
                    )
    identities = selection.factor_version_ids
    if identities is None:
        identities = sorted(versions, key=lambda identity: (versions[identity].factor_id, identity))
    if not set(identities) <= versions.keys():
        raise ExperimentRefused("not_found", RefusalKind.NOT_FOUND)
    return [versions[identity] for identity in identities]


def _validate_columns(
    selection: PreparedSelection,
    columns: Sequence[PreparedFactorColumn],
    responses: Sequence[PreparedResponse],
) -> None:
    factor_ids = {column.factor_version_id: column for column in columns}
    response_ids = {response.id for response in responses}
    for operation, selector in (("sort", selection.sort), ("filter", selection.value_filter)):
        if selector is None:
            continue
        if selector.kind == "factor":
            column = factor_ids.get(selector.factor_version_id)
            if column is None:
                raise ExperimentRefused(f"matrix_{operation}_factor_not_selected")
            if operation == "filter" and column.kind != "numeric":
                raise ExperimentRefused("matrix_filter_factor_not_numeric")
        if selector.kind == "response" and selector.response_id not in response_ids:
            raise ExperimentRefused(f"matrix_{operation}_response_not_selected")
    if selection.sort_response_id is not None and selection.sort_response_id not in response_ids:
        raise ExperimentRefused("matrix_sort_response_not_selected")


def _decimal_identity(value: str) -> list[int | str]:
    number = Decimal(value)
    if number.is_zero():
        return [0, "0", 0]
    sign, digits, exponent = number.as_tuple()
    coefficient = "".join(str(digit) for digit in digits)
    shortened = coefficient.rstrip("0")
    return [sign, shortened, type_cast(int, exponent) + len(coefficient) - len(shortened)]


def _treatment_id(
    row: PreparedRun,
    source: ConditionKindInput | None,
    factor_universe: Set[UUID],
) -> str:
    unit = row.unit
    assignments = [item for item in unit.conditions if item.kind == source] if unit else []
    if not assignments or {item.factor_id for item in assignments} != factor_universe:
        key = {"condition_kind": source, "individual_run_id": str(row.id)}
    else:
        unit = type_cast(PreparedUnit, unit)
        key = {
            "condition_kind": source,
            "membership": row.membership,
            "sample_role": unit.sample_role,
            "design_role": unit.design_role,
            "block_label": unit.block_label,
            "replicate_group": unit.replicate_group,
            "assignments": [
                {
                    "factor_id": str(item.factor_id),
                    "factor_version_id": str(item.factor_version_id),
                    "value_numeric": (
                        _decimal_identity(item.value_numeric)
                        if item.value_numeric is not None
                        else None
                    ),
                    "value_categorical": item.value_categorical,
                    "unit_id": str(item.unit_id) if item.unit_id is not None else None,
                    "dimensionless": item.dimensionless,
                }
                for item in sorted(
                    assignments, key=lambda item: (item.factor_id, item.factor_version_id)
                )
            ],
        }
    return canonical_digest(key, ARTIFACT_V1)


def project_matrix(study: PreparedStudy) -> PreparedStudy:
    """Filter, sort and group the complete original cohort without changing its totals."""
    _budget(study)
    selection = study.selection.model_copy(
        update={field: getattr(study.selection, field) for field in MATRIX_CONTROL_FIELDS}
    )
    transformed = (
        selection.sort is not None
        or selection.sort_response_id is not None
        or selection.value_filter is not None
        or selection.group_by is not None
        or selection.condition_kind is not None
        or selection.factor_version_ids is not None
    )
    if study.over_capacity and transformed:
        raise ExperimentRefused("prepared_cohort_over_capacity", RefusalKind.CONFLICT)
    columns = _factor_columns(study.rows, selection)
    _validate_columns(selection, columns, study.responses)
    if selection.condition_kind is not None:
        selection = selection.model_copy(
            update={
                "factor_version_ids": [column.factor_version_id for column in columns],
            }
        )
    rows = study.rows
    _budget(
        study.model_copy(
            update={
                "selection": selection,
                "factor_columns": columns,
                "filtered_runs": len(rows) if study.cohort_complete else None,
                "treatment_groups": [],
            }
        )
    )
    predicate = selection.value_filter
    if predicate is not None:
        compare = {
            "lt": operator.lt,
            "lte": operator.le,
            "eq": operator.eq,
            "gte": operator.ge,
            "gt": operator.gt,
        }[predicate.operator]
        threshold = Decimal(predicate.value)
        rows = [
            row
            for row in rows
            if (value := _column_value(row, predicate, selection)) is not None
            and compare(value, threshold)
        ]
    rows = order_runs(rows, selection)
    groups = []
    if selection.group_by is not None:
        universe = {
            item.factor_id
            for row in study.rows
            if row.unit is not None
            for item in row.unit.conditions
            if item.kind == selection.condition_kind
        }
        members = {}
        for row in rows:
            identity = _treatment_id(row, selection.condition_kind, universe)
            members.setdefault(identity, []).append(row)
        rows = [row for group in members.values() for row in group]
        groups = [
            PreparedTreatmentGroup(
                id=identity,
                run_ids=[row.id for row in group],
                total_runs=len(group),
                first_member_index=0,
                visible_runs=len(group),
                continued_before=False,
                continued_after=False,
            )
            for identity, group in members.items()
        ]
    result = study.model_copy(
        update={
            "selection": selection,
            "rows": rows,
            "resolved_run_ids": [row.id for row in rows],
            "factor_columns": columns,
            "filtered_runs": len(rows) if study.cohort_complete else None,
            "treatment_groups": groups,
        }
    )
    _budget(result)
    return result


def page_matrix(study: PreparedStudy) -> PreparedStudy:
    """Slice actual runs and carry treatment continuation metadata into the page."""
    if not study.cohort_complete:
        return study
    start = study.selection.offset
    rows = study.rows[start : start + study.selection.limit]
    visible = {row.id for row in rows}
    groups = []
    for group in study.treatment_groups:
        identities = [identity for identity in group.run_ids if identity in visible]
        if not identities:
            continue
        first = group.run_ids.index(identities[0])
        groups.append(
            group.model_copy(
                update={
                    "run_ids": identities,
                    "first_member_index": first,
                    "visible_runs": len(identities),
                    "continued_before": first > 0,
                    "continued_after": first + len(identities) < group.total_runs,
                }
            )
        )
    return study.model_copy(update={"rows": rows, "treatment_groups": groups})


def prepare_study(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
) -> PreparedStudy:
    """Read a complete supported cohort, filtered, sorted and grouped."""
    return project_matrix(prepare_cohort(db, workspace_id, experiment_id, selection))


def prepare_cohort(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
    *,
    require_complete: bool = True,
) -> PreparedStudy:
    """Read every candidate run before any filter, sort or grouping.

    The cohort is complete, or an explicitly incomplete bounded legacy page. The caller
    owns a scientific read-only snapshot, or the completion command's fenced
    transaction. Complete operations never silently accept a truncated cohort.
    """
    experiment = visible_experiment(db, workspace_id, experiment_id)
    total_responses, responses, active_specs = _responses(
        db, workspace_id, experiment_id, selection.response_ids
    )
    response_ids = [response.id for response in responses]
    if selection.sort_response_id is not None and selection.sort_response_id not in response_ids:
        raise ExperimentRefused("matrix_sort_response_not_selected")
    epoch = read_catalog_epoch(db)
    plan = prepared_refresh_plan(db)
    plan_id, plan_digest = (plan.id, plan.plan_digest) if plan is not None else (None, None)
    query, references = resolve_cohort(db, workspace_id, experiment_id, selection)
    totals = _totals(db, query, workspace_id, experiment_id, total_responses)
    over_capacity = totals.home_runs > PLANNING_LIMITS["home_runs"]
    if over_capacity and (
        require_complete
        or selection.sort_response_id is not None
        or selection.sort is not None
        or selection.value_filter is not None
        or selection.group_by is not None
        or selection.condition_kind is not None
        or selection.factor_version_ids is not None
    ):
        raise ExperimentRefused("prepared_cohort_over_capacity", RefusalKind.CONFLICT)
    if over_capacity:
        query = query.order_by(Run.id).offset(selection.offset).limit(selection.limit)
    else:
        query = query.order_by(Run.id).limit(
            PLANNING_LIMITS["home_runs"] + PLANNING_LIMITS["reference_runs"]
        )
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
    dependencies = prepared_refresh_dependencies(
        workspace_id,
        experiment,
        run_rows,
        responses,
        active_specs,
        epoch,
        plan,
        references,
    )
    refresh_jobs = matching_response_jobs(
        db, workspace_id, experiment_id, [identity.digest for identity in dependencies.values()]
    )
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
                response,
                active_specs[response.id],
                consumed,
                row["data_revision"],
                epoch,
                plan_id,
                plan_digest,
                found,
                jobs.get((row["id"], response.id)),
            )
            identity = dependencies.get((row["id"], response.id))
            if identity is not None:
                matching = refresh_jobs.get(identity.digest)
                status = (
                    "current"
                    if cell.freshness == "current"
                    else (
                        matching.state
                        if matching is not None and matching.state != "succeeded"
                        else "needed"
                    )
                )
                cell = cell.model_copy(
                    update={
                        "refresh": PreparedRefresh(
                            dependency_digest=identity.digest,
                            status=status,
                            job_id=matching.id if matching is not None else None,
                        )
                    }
                )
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
            raise ExperimentRefused("prepared_payload_too_large", RefusalKind.TOO_LARGE)
        rows.append(prepared)
    return PreparedStudy(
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


def read_study_matrix(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    selection: PreparedSelection,
) -> PreparedStudy:
    """Return a bounded matrix page with complete scope identities and totals."""
    cohort = prepare_cohort(db, workspace_id, experiment_id, selection, require_complete=False)
    return page_matrix(project_matrix(cohort))
