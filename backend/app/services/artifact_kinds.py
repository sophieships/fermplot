"""Prepare artifact evidence through the bounded scientific query services.

Table and KPI kinds read only retained executions via the prepared study reader;
they never query observation tables or recompute scalars.
"""

from __future__ import annotations

from typing import Any, overload
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.clock import utc_now
from app.core.digests import (
    definition_digest,
    payload_digest,
    presentation_digest,
)
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    ArtifactEdgeKind,
    Run,
)
from app.schemas.artifact_kpi import KpiContributor, KpiPayload
from app.schemas.artifacts import (
    RENDERER_PROFILE,
    ArtifactSpec,
    KpiSpec,
    MarkdownSpec,
    ResponseTablePayload,
    ResponseTableSpec,
    TimeseriesSpec,
)
from app.schemas.auth import Principal
from app.schemas.effects_artifacts import EffectsSpec
from app.schemas.prepared_study import (
    MATRIX_CONTROL_FIELDS,
    PreparedCell,
    PreparedResponse,
    PreparedRun,
    PreparedStudy,
)
from app.schemas.scientific_queries import CompareCapture
from app.schemas.study_summary import ResponseSummary, SummaryOptions
from app.schemas.treatment_comparison_specs import TreatmentComparisonSpec
from app.services.artifact_effects import (
    LoadedEffectsArtifact,
    load_effects_artifact,
    render_effects_artifact,
)
from app.services.artifact_markdown import prepare_markdown
from app.services.artifact_preparation import (
    ArtifactEvidence,
    PreparedArtifact,
    checked_payload,
    input_vector_hash,
)
from app.services.artifact_response_evidence import (
    frozen_cells,
    kpi_scope,
    kpi_treatments,
    kpi_value,
    pinned_cells,
    prepared_manifest,
    response_edges,
)
from app.services.artifact_timeseries import prepare_timeseries
from app.services.artifact_treatment_comparison import prepare_treatment_comparison
from app.services.cohort import resolve_cohort
from app.services.scientific_queries import CohortCache, build_prepared_study_and_cohort
from app.services.study_summary import summarize_study


def _presentation(spec: ArtifactSpec) -> dict[str, object]:
    """Return the display-only part of a definition, separate from its scientific input."""
    if isinstance(spec, TimeseriesSpec):
        return {
            "title": spec.title,
            "point_budget": spec.query.point_budget,
            "alignment": spec.query.alignment,
            "include_events": spec.query.include_events,
            "include_phases": spec.query.include_phases,
        }
    if isinstance(spec, ResponseTableSpec):
        return {
            "title": spec.title,
            "limit": spec.query.limit,
            "offset": spec.query.offset,
            "sort_response_id": spec.query.sort_response_id,
            "direction": spec.query.direction,
            **spec.query.model_dump(mode="json", include=set(MATRIX_CONTROL_FIELDS)),
        }
    if isinstance(spec, TreatmentComparisonSpec):
        return {"title": spec.title, **spec.display.model_dump(mode="json")}
    if isinstance(spec, KpiSpec):
        return {
            "title": spec.title,
            "statistic": spec.statistic,
            "block_label": spec.block_label,
            "sample_role": spec.sample_role,
            **({"by_treatment": True} if spec.by_treatment else {}),
        }
    return {"title": spec.title}


def _cohort_revisions(db: Session, workspace_id: UUID, study: PreparedStudy) -> dict[UUID, int]:
    """Read data revisions for all candidate runs, including off-page and filtered-out rows.

    Filtered-out candidates must remain in the freshness fence because a later scalar
    change can bring them onto the page.
    """
    if study.selection.value_filter is not None:
        query, _ = resolve_cohort(db, workspace_id, study.experiment_id, study.selection)
        return {
            run_id: int(revision)
            for run_id, revision in db.execute(
                query.with_only_columns(Run.id, Run.data_revision).order_by(Run.id).limit(512)
            ).all()
        }
    revisions = {row.id: int(row.data_revision) for row in study.rows}
    missing = [run_id for run_id in study.resolved_run_ids if run_id not in revisions]
    if missing:
        revisions.update(
            {
                run_id: int(revision)
                for run_id, revision in db.execute(
                    select(Run.id, Run.data_revision).where(
                        Run.id.in_(missing), Run.workspace_id == workspace_id
                    )
                ).all()
            }
        )
    return revisions


def _prepared_edges(
    db: Session,
    workspace_id: UUID,
    study: PreparedStudy,
    pinned: list[tuple[PreparedRun, PreparedCell]],
) -> list[dict[str, Any]]:
    """Build dependency edges for study context, all candidate runs, and retained scalars.

    Runs without retained scalars still need run edges so data changes are detected;
    uncomputed cells have no execution to pin and are recorded in the manifest selection.
    """
    edges: list[dict[str, Any]] = [
        {
            "edge_kind": ArtifactEdgeKind.EXPERIMENT.value,
            "experiment_id": study.experiment_id,
            "context_revision": int(study.context_revision),
        }
    ]
    revisions = _cohort_revisions(db, workspace_id, study)
    edges.extend(
        {
            "edge_kind": ArtifactEdgeKind.RUN.value,
            "run_id": run_id,
            "data_revision": revisions[run_id],
        }
        for run_id in revisions
    )
    return edges + response_edges(study.experiment_id, pinned)


def _prepare_response_table(
    db: Session, actor: Principal, spec: ResponseTableSpec, cohorts: CohortCache | None
) -> ArtifactEvidence:
    workspace_id = active_workspace(actor).id
    study, cohort = build_prepared_study_and_cohort(
        db, actor, spec.query, by_treatment=True, cohorts=cohorts
    )
    payload = ResponseTablePayload(kind="response_table:v1", matrix=study)
    warnings: list[dict[str, object]] = (
        [{"code": "prepared_cohort_incomplete", "message": "The selected cohort is truncated"}]
        if not study.cohort_complete
        else []
    )
    pinned = pinned_cells(study, cohort, None)
    cells = frozen_cells(pinned)
    return (
        payload.model_dump(mode="json"),
        _prepared_edges(db, workspace_id, study, pinned),
        prepared_manifest(study, cells),
        {"warnings": warnings, "cells": cells},
    )


def _summary_for(
    study: PreparedStudy, response_id: UUID
) -> tuple[ResponseSummary, PreparedResponse]:
    summary = summarize_study(study, SummaryOptions())
    for entry in summary.responses:
        if entry.response.id == response_id:
            return entry, entry.response
    raise Refusal(RefusalKind.INVALID, "artifact_response_not_selected", headers=NO_STORE)


def _kpi_contributor(row: PreparedRun, cell: PreparedCell) -> KpiContributor:
    scalar = cell.scalar
    if scalar is None or scalar.value is None:
        raise ValueError("An eligible KPI contributor needs a scalar value")
    run_id, result_id, manifest_id = (
        cell.analysis_run_id,
        cell.analysis_result_id,
        cell.input_manifest_id,
    )
    if run_id is None or result_id is None or manifest_id is None:
        raise ValueError(
            "An eligible KPI contributor needs analysis_run_id, analysis_result_id "
            "and input_manifest_id"
        )
    return KpiContributor(
        run_id=row.id,
        run_label=row.name,
        sample_role=row.unit.sample_role if row.unit is not None else None,
        block_label=row.unit.block_label if row.unit is not None else None,
        value=scalar.value,
        analysis_run_id=run_id,
        analysis_result_id=result_id,
        input_manifest_id=manifest_id,
    )


def kpi_payload(study: PreparedStudy, spec: KpiSpec) -> KpiPayload:
    """Resolve the same statistic and contributors for review and capture."""
    summary, response = _summary_for(study, spec.response_id)
    treatments = kpi_treatments(study, response, spec) if spec.by_treatment else None
    scope = kpi_scope(
        study.rows,
        spec.response_id,
        spec,
        treatment_run_ids={run_id for row in treatments for run_id in row.run_ids}
        if treatments is not None
        else None,
    )
    value = kpi_value(summary, spec, scope)
    unit = summary.output_unit.symbol if summary.output_unit is not None else summary.balance_unit
    return KpiPayload(
        kind="kpi:v1",
        response_id=response.id,
        response_label=response.label,
        objective=response.objective.value,
        statistic=spec.statistic,
        block_label=spec.block_label,
        all_blocks=True if spec.block_label is None else None,
        sample_role=spec.sample_role,
        value=value if treatments is None else None,
        unit_symbol=unit,
        candidate_count=scope.candidate_count,
        eligible_count=len(scope.entries),
        exclusions=scope.exclusions,
        contributors=[_kpi_contributor(row, cell) for row, cell in scope.entries],
        treatments=treatments,
    )


def _prepare_kpi(
    db: Session, actor: Principal, spec: KpiSpec, cohorts: CohortCache | None = None
) -> ArtifactEvidence:
    workspace_id = active_workspace(actor).id
    query = (
        spec.query.model_copy(update={"sort_response_id": None})
        if spec.by_treatment
        else spec.query
    )
    study, cohort = build_prepared_study_and_cohort(
        db,
        actor,
        query,
        by_treatment=spec.by_treatment,
        whole_cohort=spec.by_treatment,
        cohorts=cohorts,
    )
    payload = kpi_payload(study, spec)
    pinned = pinned_cells(study, cohort, {spec.response_id})
    cells = frozen_cells(pinned)
    manifest = prepared_manifest(study, cells)
    manifest["selection"]["response_id"] = str(spec.response_id)
    manifest["selection"]["statistic"] = spec.statistic
    manifest["selection"]["block_label"] = spec.block_label
    manifest["selection"]["sample_role"] = spec.sample_role
    if spec.by_treatment:
        manifest["selection"]["by_treatment"] = True
    return (
        payload.model_dump(mode="json"),
        _prepared_edges(db, workspace_id, study, pinned),
        manifest,
        {"warnings": [], "cells": cells},
    )


@overload
def prepare_artifact(
    db: Session,
    actor: Principal,
    spec: TimeseriesSpec | ResponseTableSpec | KpiSpec | MarkdownSpec | TreatmentComparisonSpec,
    *,
    expected_capture: CompareCapture | None = None,
    cohorts: CohortCache | None = None,
) -> PreparedArtifact: ...


@overload
def prepare_artifact(
    db: Session,
    actor: Principal,
    spec: ArtifactSpec,
    *,
    expected_capture: CompareCapture | None = None,
    cohorts: CohortCache | None = None,
) -> PreparedArtifact | LoadedEffectsArtifact: ...


def prepare_artifact(
    db: Session,
    actor: Principal,
    spec: ArtifactSpec,
    *,
    expected_capture: CompareCapture | None = None,
    cohorts: CohortCache | None = None,
) -> PreparedArtifact | LoadedEffectsArtifact:
    """Prepare artifact evidence in the caller's snapshot, deferring Effects fitting.

    Enforce the typed scientific query payload byte ceiling before publication. For Effects,
    return detached inputs so ``render_artifact`` can fit them and enforce the ceiling after
    the snapshot closes.

    Raises:
        HTTPException: Selection or payload exceeded a ceiling, target was hidden, or
            kind preconditions failed.
        CompareCaptureChanged: A comparison is no longer the one its capture names.
        ExperimentRefused: The prepared study refused the selection.
    """
    match spec:
        case TimeseriesSpec():
            evidence = prepare_timeseries(db, actor, spec, expected_capture)
        case ResponseTableSpec():
            evidence = _prepare_response_table(db, actor, spec, cohorts)
        case KpiSpec():
            evidence = _prepare_kpi(db, actor, spec, cohorts)
        case MarkdownSpec():
            evidence = prepare_markdown(db, actor, spec)
        case TreatmentComparisonSpec():
            evidence = prepare_treatment_comparison(db, actor, spec)
        case EffectsSpec():
            return load_effects_artifact(db, actor, spec)
    return _assemble_artifact(spec, evidence)


def render_artifact(loaded: PreparedArtifact | LoadedEffectsArtifact) -> PreparedArtifact:
    """Finish rendering detached Effects evidence after the snapshot closes.

    Raises:
        HTTPException: Effects payload exceeded the ceiling (413) or response results
            are not current.
    """
    if isinstance(loaded, LoadedEffectsArtifact):
        return _assemble_artifact(loaded.spec, render_effects_artifact(loaded))
    return loaded


def _assemble_artifact(spec: ArtifactSpec, evidence: ArtifactEvidence) -> PreparedArtifact:
    payload, edges, manifest, extra = evidence
    ordered = tuple({**edge, "ordinal": index} for index, edge in enumerate(edges))
    canonical_payload, size = checked_payload(payload)
    return PreparedArtifact(
        kind=spec.kind,
        payload=canonical_payload,
        payload_bytes=size,
        warnings=extra["warnings"],
        edges=ordered,
        definition_hash=definition_digest(
            kind=spec.kind, title=spec.title, spec=spec.model_dump(mode="json")
        ),
        presentation_hash=presentation_digest(
            kind=spec.kind,
            renderer_profile=RENDERER_PROFILE,
            presentation=_presentation(spec),
        ),
        input_vector_hash=input_vector_hash(ordered, manifest["selection"]),
        payload_hash=payload_digest(canonical_payload),
        captured_at=utc_now(),
        cells=tuple(extra.get("cells", ())),
        effects=extra.get("effects"),
        reviewed_catalog=extra.get("reviewed_catalog"),
        **manifest,
    )
