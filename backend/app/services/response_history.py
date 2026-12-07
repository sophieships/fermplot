"""Bounded immutable response history with exact science and separate runtime changes."""

import json
from collections.abc import Sequence
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, JsonValue, ValidationError
from sqlalchemy import Row, Select, Text, and_, cast, func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session

from app.core.authorization import workspace_not_found
from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes, canonical_digest
from app.kernel.wire import NO_STORE
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    ExperimentReferenceRun,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    ExperimentResponseValueChange,
    Job,
    ResponseJob,
    Run,
    ScientificBlob,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
)
from app.schemas.rate_interval import rate_interval
from app.schemas.response_history import (
    ResponseFieldChange,
    ResponseHistoryDependencies,
    ResponseHistoryDiff,
    ResponseHistoryEntry,
    ResponseHistoryMetadata,
    ResponseHistoryPage,
    ResponseHistoryScience,
    ResponseInputEvidence,
    ResponsePublication,
)
from app.schemas.retained_inputs import (
    ResponseValueChange,
    RetainedManifestContext,
    RetainedScalarResult,
    RetainedUnit,
)
from app.services.experiments import visible_experiment
from app.services.pilot_catalogue_plans import active_plan
from app.services.response_dependencies import (
    CurrentCellInputs,
    CurrentResponseDigests,
    published_results,
    stale_reasons,
)
from app.services.response_spec_versions import latest_spec_version, latest_spec_versions
from app.services.scientific_catalog import read_catalog_epoch

HISTORY_BYTES = 5 * 1024**2
SCALAR_METADATA_FIELDS = frozenset({"run_id", "implementation_digest"})


def check_history_visibility(
    db: Session, workspace_id: UUID, experiment_id: UUID, response_id: UUID, run_id: UUID
) -> None:
    """Resolve the complete history scope before role detail or retained evidence reads."""
    visible_experiment(db, workspace_id, experiment_id)
    definition = db.scalar(
        select(ExperimentResponseDefinition.id).where(
            ExperimentResponseDefinition.id == response_id,
            ExperimentResponseDefinition.workspace_id == workspace_id,
            ExperimentResponseDefinition.experiment_id == experiment_id,
        )
    )
    historical = (
        select(ResponseJob.id)
        .where(
            ResponseJob.workspace_id == workspace_id,
            ResponseJob.experiment_id == experiment_id,
            ResponseJob.response_id == response_id,
            ResponseJob.run_id == run_id,
        )
        .exists()
    )
    referenced = (
        select(ExperimentReferenceRun.id)
        .where(
            ExperimentReferenceRun.workspace_id == workspace_id,
            ExperimentReferenceRun.experiment_id == experiment_id,
            ExperimentReferenceRun.run_id == run_id,
            ExperimentReferenceRun.removed_at.is_(None),
        )
        .exists()
    )
    run = db.scalar(
        select(Run.id).where(
            Run.id == run_id,
            Run.workspace_id == workspace_id,
            or_(Run.experiment_id == experiment_id, historical, referenced),
        )
    )
    if definition is None or run is None:
        raise workspace_not_found()


def _query(
    workspace_id: UUID,
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
) -> Select[tuple[object, ...]]:
    job, execution, result = ResponseJob, AnalysisRun, AnalysisResult
    change = ExperimentResponseValueChange
    manifest, version = ScientificInputManifest, ExperimentResponseSpecVersion
    chunk, blob, source = ScientificManifestChunk, ScientificBlob, ScientificManifestSource
    chunks = (
        select(
            func.jsonb_agg(
                aggregate_order_by(
                    func.jsonb_build_object(
                        "ordinal",
                        chunk.ordinal,
                        "kind",
                        chunk.kind,
                        "sha256",
                        blob.sha256,
                        "record_count",
                        chunk.record_count,
                        "byte_length",
                        chunk.byte_length,
                    ),
                    chunk.ordinal,
                )
            )
        )
        .select_from(chunk)
        .join(
            blob,
            and_(
                blob.id == chunk.blob_id,
                blob.workspace_id == chunk.workspace_id,
            ),
        )
        .where(chunk.manifest_id == manifest.id, chunk.workspace_id == workspace_id)
        .correlate(
            manifest,
        )
        .scalar_subquery()
    )
    sources = (
        select(
            func.jsonb_agg(
                aggregate_order_by(
                    func.jsonb_build_object(
                        "data_source_id",
                        source.data_source_id,
                        "uploaded_file_id",
                        source.uploaded_file_id,
                        "role",
                        source.role,
                        "sha256",
                        source.sha256,
                        "byte_length",
                        source.byte_length,
                    ),
                    source.data_source_id,
                    source.role,
                )
            )
        )
        .where(
            source.manifest_id == manifest.id,
            source.workspace_id == workspace_id,
        )
        .correlate(manifest)
        .scalar_subquery()
    )
    return (
        select(
            job.id.label("job_id"),
            job.spec_version_id,
            job.analysis_run_id,
            job.analysis_result_id,
            job.plan_registration_id,
            job.plan_digest,
            job.implementation_digest,
            job.method,
            execution.input_manifest_id,
            execution.created_at,
            execution.release,
            result.scalar_outputs,
            manifest.context,
            version.spec,
            chunks.label("input_chunks"),
            sources.label("input_sources"),
            change,
        )
        .join(Job, Job.id == job.id)
        .join(
            execution,
            and_(
                execution.id == job.analysis_run_id,
                execution.workspace_id == job.workspace_id,
                execution.run_id == job.run_id,
            ),
        )
        .join(
            result,
            and_(
                result.id == job.analysis_result_id,
                result.analysis_run_id == execution.id,
            ),
        )
        .join(
            manifest,
            and_(
                manifest.id == execution.input_manifest_id,
                manifest.workspace_id == job.workspace_id,
                manifest.run_id == job.run_id,
            ),
        )
        .join(
            version,
            and_(
                version.id == job.spec_version_id,
                version.response_id == job.response_id,
                version.experiment_id == job.experiment_id,
                version.workspace_id == job.workspace_id,
            ),
        )
        .outerjoin(change, change.new_job_id == job.id)
        .where(
            job.workspace_id == workspace_id,
            job.experiment_id == experiment_id,
            job.response_id == response_id,
            job.run_id == run_id,
        )
    )


def _bounded_rows[Columns: tuple[object, ...]](
    db: Session,
    statement: Select[Columns],
) -> Sequence[Row[Columns]]:
    selected = statement.subquery()
    size = db.execute(
        select(
            func.coalesce(
                func.sum(func.octet_length(cast(func.to_jsonb(selected.table_valued()), Text))),
                0,
            )
        ).select_from(selected)
    ).scalar_one()
    if size > HISTORY_BYTES:
        raise HTTPException(413, detail={"code": "response_history_too_large"}, headers=NO_STORE)
    return db.execute(statement).all()


def _bounded_response[Model: BaseModel](value: Model) -> Model:
    if len(value.model_dump_json().encode()) > HISTORY_BYTES:
        raise HTTPException(413, detail={"code": "response_history_too_large"}, headers=NO_STORE)
    return value


def _consumed_units(context: RetainedManifestContext) -> list[RetainedUnit]:
    units = {unit.id: unit for unit in context.units}
    consumed = set()
    roots = [context.spec.output.unit_id, context.plan.consumed_approval.canonical_unit_id]
    if context.rate is not None:
        roots.extend(
            [
                context.rate.approval.input_basis.unit_id,
                context.rate.relation.numerator_unit_id,
                *context.plan.consumed_approval.source_unit_ids,
            ]
        )
    for root in roots:
        while root is not None and root in units and root not in consumed:
            consumed.add(root)
            root = units[root].base_unit_id
    return [units[identity] for identity in sorted(consumed)]


def _entry(
    row: Row[tuple[object, ...]],
    *,
    workspace_id: UUID,
    run_id: UUID,
    published: dict[UUID, ResponsePublication],
) -> ResponseHistoryEntry:
    try:
        context = RetainedManifestContext.model_validate_json(json.dumps(row.context))
        scalar = RetainedScalarResult.model_validate_json(json.dumps(row.scalar_outputs))
        metric_name = context.metric.get("name")
        if (
            context.workspace_id != workspace_id
            or context.run_id != run_id
            or scalar.run_id != run_id
            or scalar != context.result
            or scalar.implementation_digest != row.implementation_digest
            or scalar.method != row.method
            or context.plan.plan_digest != row.plan_digest
            or context.spec.model_dump(mode="json") != row.spec
            or not isinstance(metric_name, str)
        ):
            raise ValueError("Retained history correspondence is invalid")
    except (ValidationError, ValueError, TypeError) as exc:
        raise HTTPException(
            409,
            detail={"code": "response_history_unavailable"},
            headers=NO_STORE,
        ) from exc
    units = _consumed_units(context)
    change = row.ExperimentResponseValueChange
    return ResponseHistoryEntry(
        job_id=row.job_id,
        spec_version_id=row.spec_version_id,
        analysis_run_id=row.analysis_run_id,
        analysis_result_id=row.analysis_result_id,
        input_manifest_id=row.input_manifest_id,
        created_at=row.created_at,
        publication=published.get(row.analysis_result_id),
        value_change=(
            ResponseValueChange.model_validate(change, from_attributes=True)
            if change is not None
            else None
        ),
        rate_interval=rate_interval(scalar),
        science=ResponseHistoryScience(
            spec=context.spec,
            choices=context.choices,
            scalar=scalar,
            units=units,
            rate=context.rate,
            input_evidence=ResponseInputEvidence(
                digest=canonical_digest(
                    {
                        "chunks": row.input_chunks or [],
                        "sources": row.input_sources or [],
                    },
                    ASCII_COMPACT_FINITE,
                ),
                observation_count=sum(
                    item["record_count"]
                    for item in row.input_chunks or []
                    if item["kind"] == "observations"
                ),
                provenance_count=sum(
                    item["record_count"]
                    for item in row.input_chunks or []
                    if item["kind"] == "provenance"
                ),
            ),
            output_unit=next(
                (unit for unit in units if unit.id == context.spec.output.unit_id),
                None,
            ),
            metric_id=context.spec.input.metric_id,
            metric_name=metric_name,
            acquisition=context.acquisition,
            acquisition_reason=context.acquisition_reason,
            eligible_acquisition_count=context.eligible_acquisition_count,
            output_unit_reason=context.output_unit_reason,
            window=context.window,
            selected_count=context.selected_count,
            resolver_exclusions=context.resolver_exclusions,
            run_origin_ts_utc=context.run_origin_ts_utc,
            run_origin_kind=context.run_origin_kind,
        ),
        dependencies=ResponseHistoryDependencies(
            run_data_revision=context.run_revision,
            catalogue_epoch=str(context.catalogue_epoch),
            plan_registration_id=row.plan_registration_id,
            plan_digest=row.plan_digest,
            evaluator_implementation_digest=scalar.implementation_digest,
            resolver_implementation_digest=context.resolver_implementation_digest,
        ),
        metadata=ResponseHistoryMetadata(
            runtime_python=context.runtime_python,
            runtime_implementation=context.runtime_implementation,
            release=row.release,
        ),
    )


def _published(
    db: Session,
    workspace_id: UUID,
    response_id: UUID,
    run_id: UUID,
    spec: ExperimentResponseSpecVersion | None = None,
) -> dict[UUID, ResponsePublication]:
    """Judge the cell's published result exactly as the study matrix judges it."""
    published = published_results(db, workspace_id, [response_id], [run_id]).get(
        (response_id, run_id)
    )
    if published is None:
        return {}
    spec = (
        spec
        or db.scalars(
            latest_spec_versions([response_id]).where(
                ExperimentResponseSpecVersion.workspace_id == workspace_id,
            )
        ).one()
    )
    plan = active_plan(db)
    digests = CurrentResponseDigests(
        db,
        read_catalog_epoch(db),
        plan.registration.id if plan else None,
        plan.registration.plan if plan else None,
    )
    reasons = stale_reasons(
        published.consumed,
        CurrentCellInputs(
            spec_version_id=spec.id,
            spec_version=spec.version,
            method=spec.method,
            run_data_revision=db.scalar(
                select(Run.data_revision).where(
                    Run.id == run_id,
                    Run.workspace_id == workspace_id,
                )
            ),
            input_digests=digests.inputs(published.consumed),
        ),
    )
    return {published.analysis_result_id: ResponsePublication(freshness_reasons=reasons)}


def read_response_history(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
    *,
    limit: int = 20,
    offset: int = 0,
) -> ResponseHistoryPage:
    """Read a bounded page of immutable outcomes without following retained files."""
    check_history_visibility(db, workspace_id, experiment_id, response_id, run_id)
    active = latest_spec_version(db, response_id)
    query = _query(workspace_id, experiment_id, response_id, run_id)
    total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
    published = _published(db, workspace_id, response_id, run_id, active)
    rows = _bounded_rows(
        db,
        query.order_by(
            Job.enqueue_order.desc(),
            ResponseJob.id.desc(),
        )
        .offset(offset)
        .limit(limit),
    )
    return _bounded_response(
        ResponseHistoryPage(
            experiment_id=experiment_id,
            response_id=response_id,
            run_id=run_id,
            entries=[
                _entry(row, workspace_id=workspace_id, run_id=run_id, published=published)
                for row in rows
            ],
            unavailable_reason="method_not_runnable"
            if active.spec.get("schema_version") == 2
            else None,
            total=total,
            limit=limit,
            offset=offset,
        )
    )


def _changes(before: JsonValue, after: JsonValue, path: str) -> list[ResponseFieldChange]:
    if isinstance(before, dict) and isinstance(after, dict):
        if before.keys() != after.keys():
            return [ResponseFieldChange(path=path, before=before, after=after)]
        changes = []
        for key in sorted(before):
            part = str(key).replace("~", "~0").replace("/", "~1")
            changes.extend(_changes(before.get(key), after.get(key), f"{path}/{part}"))
        return changes
    if canonical_bytes({"value": before}, ASCII_COMPACT_FINITE) == canonical_bytes(
        {"value": after}, ASCII_COMPACT_FINITE
    ):
        return []
    return [ResponseFieldChange(path=path, before=before, after=after)]


def compare_response_history(
    before: ResponseHistoryEntry,
    after: ResponseHistoryEntry,
    *,
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
) -> ResponseHistoryDiff:
    """Compare exact science, preserving origins while separating execution/build identities."""
    sciences = [entry.science.model_dump(mode="json") for entry in (before, after)]
    for science in sciences:
        science["scalar"] = {
            key: value
            for key, value in science["scalar"].items()
            if key not in SCALAR_METADATA_FIELDS
        }
    scientific_changes = _changes(sciences[0], sciences[1], "/science")
    metadata_changes = _changes(
        before.dependencies.model_dump(mode="json"),
        after.dependencies.model_dump(mode="json"),
        "/dependencies",
    ) + _changes(
        before.metadata.model_dump(mode="json"), after.metadata.model_dump(mode="json"), "/metadata"
    )
    return _bounded_response(
        ResponseHistoryDiff(
            experiment_id=experiment_id,
            response_id=response_id,
            run_id=run_id,
            before=before,
            after=after,
            scientific_changed=bool(scientific_changes),
            scientific_changes=scientific_changes,
            metadata_changes=metadata_changes,
        )
    )


def read_response_diff(
    db: Session,
    workspace_id: UUID,
    experiment_id: UUID,
    response_id: UUID,
    run_id: UUID,
    *,
    from_execution_id: UUID,
    to_execution_id: UUID,
) -> ResponseHistoryDiff:
    """Resolve both immutable executions in the exact scoped lineage before comparing them."""
    check_history_visibility(db, workspace_id, experiment_id, response_id, run_id)
    identities = {from_execution_id, to_execution_id}
    query = _query(workspace_id, experiment_id, response_id, run_id).where(
        ResponseJob.analysis_run_id.in_(identities),
    )
    visible = set(db.scalars(query.with_only_columns(ResponseJob.analysis_run_id)))
    if visible != identities:
        raise workspace_not_found()
    published = _published(db, workspace_id, response_id, run_id)
    entries = {
        row.analysis_run_id: _entry(
            row, workspace_id=workspace_id, run_id=run_id, published=published
        )
        for row in _bounded_rows(db, query)
    }
    return compare_response_history(
        entries[from_execution_id],
        entries[to_execution_id],
        experiment_id=experiment_id,
        response_id=response_id,
        run_id=run_id,
    )
