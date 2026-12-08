"""Preparation of the artifact kinds over the shared scientific query services.

Every kind reads through the same bounded services the interactive queries use, so a
saved artifact can never see more than a query may. Table and KPI evidence comes from
the prepared study reader and pins its existing immutable executions; neither kind
reaches an observation table, and neither recomputes a scalar.
"""

from __future__ import annotations

from typing import overload
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.clock import utc_now
from app.core.digests import (
    definition_digest,
    payload_digest,
    presentation_digest,
)
from app.models.domain import (
    ArtifactEdgeKind,
    ArtifactKind,
    Run,
)
from app.schemas.artifacts import (
    PAYLOAD_SCHEMA_BUILD,
    RENDERER_PROFILE,
    ArtifactScope,
    ArtifactSpec,
    KpiContributor,
    KpiPayload,
    KpiSpec,
    MarkdownPayload,
    MarkdownSpec,
    ResponseTablePayload,
    ResponseTableSpec,
    SeriesPayload,
    TimeseriesSpec,
)
from app.schemas.auth import Principal
from app.schemas.effects_artifacts import EffectsPayload, EffectsSpec
from app.schemas.prepared_study import (
    MATRIX_CONTROL_FIELDS,
    PreparedCell,
    PreparedResponse,
    PreparedRun,
    PreparedStudy,
)
from app.schemas.scientific_queries import CompareCapture
from app.schemas.study_summary import ResponseSummary, SummaryOptions
from app.services.artifact_effects import (
    LoadedEffectsArtifact,
    load_effects_artifact,
    render_effects_artifact,
)
from app.services.artifact_errors import ArtifactPreparationError
from app.services.artifact_markdown import inline_nodes, prepare_markdown
from app.services.artifact_preparation import PreparedArtifact, checked_payload, input_vector_hash
from app.services.artifact_response_evidence import (
    frozen_cells,
    kpi_scope,
    kpi_value,
    pinned_cells,
    prepared_manifest,
    response_edges,
)
from app.services.artifact_timeseries import prepare_timeseries
from app.services.cohort import resolve_cohort
from app.services.scientific_queries import build_prepared_study_and_cohort
from app.services.study_summary import summarize_study


def _presentation(spec: ArtifactSpec) -> dict:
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
    if isinstance(spec, KpiSpec):
        return {
            "title": spec.title,
            "statistic": spec.statistic,
            "block_label": spec.block_label,
            "sample_role": spec.sample_role,
        }
    return {"title": spec.title}


def _cohort_revisions(db: Session, workspace_id: UUID, study: PreparedStudy) -> dict[UUID, int]:
    """Read candidate revisions, including off-page and currently filtered-out runs.

    A candidate whose scalar changes can enter the filtered page. Its revision must
    remain in the freshness fence even when no matching row is currently displayed.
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
) -> list[dict]:
    """Pin the study context, every resolved run and every immutable scalar execution.

    A run is pinned whether or not it carried a retained scalar, because a cohort row
    whose cells were all missing is still part of what the evidence displays: without its
    own edge nothing would ever report that run's data moving on. A cell with no result
    has no execution to pin; the manifest's selection names it instead.
    """
    edges: list[dict] = [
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
    db: Session, actor: Principal, spec: ResponseTableSpec
) -> tuple[dict, list[dict], dict, dict]:
    workspace_id = active_workspace(actor).id
    study, cohort = build_prepared_study_and_cohort(db, actor, spec.query)
    payload = ResponseTablePayload(kind="response_table:v1", matrix=study)
    warnings = (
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
    raise ArtifactPreparationError("artifact_response_not_selected")


def _prepare_kpi(
    db: Session, actor: Principal, spec: KpiSpec
) -> tuple[dict, list[dict], dict, dict]:
    workspace_id = active_workspace(actor).id
    study, cohort = build_prepared_study_and_cohort(db, actor, spec.query)
    summary, response = _summary_for(study, spec.response_id)
    scope = kpi_scope(study, spec.response_id, spec)
    value = kpi_value(summary, spec, scope)
    unit = summary.output_unit.symbol if summary.output_unit is not None else summary.balance_unit
    payload = KpiPayload(
        kind="kpi:v1",
        response_id=response.id,
        response_label=response.label,
        objective=response.objective.value,
        statistic=spec.statistic,
        block_label=spec.block_label,
        all_blocks=True if spec.block_label is None else None,
        sample_role=spec.sample_role,
        value=value,
        unit_symbol=unit,
        candidate_count=scope.candidate_count,
        eligible_count=len(scope.entries),
        exclusions=scope.exclusions,
        contributors=[
            KpiContributor(
                run_id=row.id,
                run_label=row.name,
                sample_role=row.unit.sample_role if row.unit is not None else None,
                block_label=row.unit.block_label if row.unit is not None else None,
                value=cell.scalar.value,
                analysis_run_id=cell.analysis_run_id,
                analysis_result_id=cell.analysis_result_id,
                input_manifest_id=cell.input_manifest_id,
            )
            for row, cell in scope.entries
        ],
    )
    pinned = pinned_cells(study, cohort, {spec.response_id})
    cells = frozen_cells(pinned)
    manifest = prepared_manifest(study, cells)
    manifest["selection"]["response_id"] = str(spec.response_id)
    manifest["selection"]["statistic"] = spec.statistic
    manifest["selection"]["block_label"] = spec.block_label
    manifest["selection"]["sample_role"] = spec.sample_role
    return (
        payload.model_dump(mode="json"),
        _prepared_edges(db, workspace_id, study, pinned),
        manifest,
        {"warnings": [], "cells": cells},
    )


# The one place a kind's name, its two schemas and its preparation mode are declared.
KIND_REGISTRY = (
    ("timeseries:v1", TimeseriesSpec, SeriesPayload, "Time series", True),
    ("response_table:v1", ResponseTableSpec, ResponseTablePayload, "Response table", True),
    ("kpi:v1", KpiSpec, KpiPayload, "Key performance indicator", True),
    ("markdown:v1", MarkdownSpec, MarkdownPayload, "Narrative", False),
    (ArtifactKind.EFFECTS.value, EffectsSpec, EffectsPayload, "Effects", False),
)


def supports_async_preparation(kind: str) -> bool:
    """Report whether this kind's evidence may be prepared in a durable request."""
    return next(entry[4] for entry in KIND_REGISTRY if entry[0] == kind)


def definition_scope(kind: str, spec: dict) -> ArtifactScope:
    """Count what one stored definition names, for a listing to say what it covers."""
    model = next(entry[1] for entry in KIND_REGISTRY if entry[0] == kind)
    definition = model.model_validate(spec)
    if isinstance(definition, MarkdownSpec):
        cited = {
            node.materialization_id
            for block in definition.blocks
            for node in inline_nodes(block)
            if node.type == "citation"
        }
        return ArtifactScope(
            run_count=None,
            metric_count=None,
            response_count=None,
            citation_count=len(cited) or None,
        )
    if isinstance(definition, TimeseriesSpec):
        metrics = definition.query.metric_ids
        return ArtifactScope(
            run_count=len(definition.query.run_ids),
            metric_count=len(metrics) if metrics else None,
            response_count=None,
            citation_count=None,
        )
    if isinstance(definition, EffectsSpec):
        return ArtifactScope(
            run_count=None, metric_count=None, response_count=1, citation_count=None
        )
    runs = definition.query.run_ids
    responses = (
        [definition.response_id]
        if isinstance(definition, KpiSpec)
        else definition.query.response_ids
    )
    return ArtifactScope(
        run_count=len(runs) if runs else None,
        metric_count=None,
        response_count=len(responses) if responses else None,
        citation_count=None,
    )


@overload
def prepare_artifact(
    db: Session,
    actor: Principal,
    spec: TimeseriesSpec | ResponseTableSpec | KpiSpec | MarkdownSpec,
    *,
    expected_capture: CompareCapture | None = None,
) -> PreparedArtifact: ...


@overload
def prepare_artifact(
    db: Session,
    actor: Principal,
    spec: ArtifactSpec,
    *,
    expected_capture: CompareCapture | None = None,
) -> PreparedArtifact | LoadedEffectsArtifact: ...


def prepare_artifact(
    db: Session,
    actor: Principal,
    spec: ArtifactSpec,
    *,
    expected_capture: CompareCapture | None = None,
) -> PreparedArtifact | LoadedEffectsArtifact:
    """Prepare evidence in the caller's snapshot, deferring the Effects fit.

    The evidence is refused above the same byte ceiling a typed query refuses at, so a
    preview never returns a body the equivalent query would refuse and a command never
    reaches the column check with an oversized payload. Effects evidence is checked when
    ``render_artifact`` fits it.

    Raises:
        HTTPException: The selection exceeded a shared ceiling, produced evidence past
            the payload ceiling (413), named a hidden object, or the kind's own
            preconditions were not met.
        ExperimentRefused: The prepared study refused the selection.
    """
    match spec:
        case TimeseriesSpec():
            evidence = prepare_timeseries(db, actor, spec, expected_capture)
        case ResponseTableSpec():
            evidence = _prepare_response_table(db, actor, spec)
        case KpiSpec():
            evidence = _prepare_kpi(db, actor, spec)
        case MarkdownSpec():
            evidence = prepare_markdown(db, actor, spec)
        case EffectsSpec():
            return load_effects_artifact(db, actor, spec)
    return _assemble_artifact(spec, evidence)


def render_artifact(loaded: PreparedArtifact | LoadedEffectsArtifact) -> PreparedArtifact:
    """Finish rendering any detached Effects evidence after the snapshot closes.

    Raises:
        HTTPException: The Effects evidence passed the payload ceiling (413), or the
            response's results are not current.
    """
    if isinstance(loaded, LoadedEffectsArtifact):
        return _assemble_artifact(loaded.spec, render_effects_artifact(loaded))
    return loaded


def _assemble_artifact(
    spec: ArtifactSpec, evidence: tuple[dict, list[dict], dict, dict]
) -> PreparedArtifact:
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
        **manifest,
    )


def kind_catalogue() -> list[dict]:
    """Describe every implemented kind, its schemas and its preparation options."""
    return [
        {
            "kind": kind,
            "title": title,
            "renderer_profile": RENDERER_PROFILE,
            "renderer_build": PAYLOAD_SCHEMA_BUILD,
            "supports_async_preparation": asynchronous,
            "spec_schema": model.model_json_schema(),
            "payload_schema": payload.model_json_schema(),
        }
        for kind, model, payload, title, asynchronous in KIND_REGISTRY
    ]
