"""Preparation of the artifact kinds over the shared scientific query services.

Every kind reads through the same bounded services the interactive queries use, so a
saved artifact can never see more than a query may. Table and KPI evidence comes from
the prepared study reader and pins its existing immutable executions; neither kind
reaches an observation table, and neither recomputes a scalar.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.artifact_vocabulary import ArtifactKindName
from app.core.authorization import active_workspace
from app.core.clock import utc_now
from app.core.digests import (
    ARTIFACT_V1,
    canonical_bytes,
    canonical_object,
    definition_digest,
    input_vector_digest,
    payload_digest,
    presentation_digest,
)
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    ArtifactEdgeKind,
    ArtifactKind,
    ArtifactManifestKind,
    ArtifactMaterialization,
    Experiment,
    Run,
)
from app.models.effects_captures import ExperimentEffectsCapture
from app.schemas.artifacts import (
    NARRATIVE_BYTES,
    PAYLOAD_SCHEMA_BUILD,
    RENDERER_PROFILE,
    ArtifactScope,
    ArtifactSpec,
    KpiContributor,
    KpiPayload,
    KpiSpec,
    MarkdownPayload,
    MarkdownSpec,
    NarrativeBlock,
    NarrativeInline,
    ResolvedCitation,
    ResponseTablePayload,
    ResponseTableSpec,
    SeriesPayload,
    TimeseriesSpec,
)
from app.schemas.auth import Principal
from app.schemas.effects_artifacts import EffectsPayload, EffectsPreviewPayload, EffectsSpec
from app.schemas.prepared_study import (
    MATRIX_CONTROL_FIELDS,
    PreparedCell,
    PreparedResponse,
    PreparedRun,
    PreparedSelection,
    PreparedStudy,
)
from app.schemas.scientific_queries import PAYLOAD_BYTES, CompareCapture
from app.schemas.study_effects import EffectsFit, StudyEffectsRead
from app.schemas.study_summary import ResponseSummary, SummaryOptions
from app.services.artifact_errors import ArtifactPreparationError
from app.services.artifact_timeseries import prepare_timeseries
from app.services.cohort import resolve_cohort
from app.services.effects_captures import capture_effects
from app.services.scientific_queries import build_prepared_study_and_cohort
from app.services.study_effects_queries import read_study_effects
from app.services.study_summary import summarize_study, summary_exclusion


@dataclass(frozen=True)
class FrozenCell:
    """One response cell as preparation saw it: its result, if any, and why it was stale."""

    response_id: UUID
    run_id: UUID
    analysis_result_id: UUID | None
    reasons: frozenset[str]


@dataclass(frozen=True)
class PreparedArtifact:
    """Detached result of preparing one definition under one scientific snapshot."""

    kind: ArtifactKindName
    payload: dict
    payload_bytes: int
    warnings: list[dict]
    manifest_kind: str
    selection: dict
    catalog_fingerprint: str | None
    catalogue_epoch: int | None
    discovered_series_count: int | None
    original_point_count: int | None
    retained_point_count: int | None
    reduction_algorithm: str | None
    reduction_version: int | None
    edges: tuple[dict, ...]
    definition_hash: str
    presentation_hash: str
    input_vector_hash: str
    payload_hash: str
    captured_at: datetime
    cells: tuple[FrozenCell, ...] = ()
    effects: StudyEffectsRead | None = None

    @property
    def renderer_profile(self) -> str:
        """Name the profile this payload was captured for."""
        return RENDERER_PROFILE

    @property
    def renderer_build(self) -> str:
        """Name the payload schema build that produced these bytes."""
        return PAYLOAD_SCHEMA_BUILD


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


def _deciding_responses(selection: PreparedSelection) -> set[UUID]:
    """Name the responses whose values decide which runs the page shows."""
    deciding = {selection.sort_response_id}
    for control in (selection.value_filter, selection.sort):
        if control is not None and control.kind == "response":
            deciding.add(control.response_id)
    return {response_id for response_id in deciding if response_id is not None}


def _pinned_cells(
    study: PreparedStudy, cohort: PreparedStudy, response_ids: set[UUID] | None
) -> list[tuple[PreparedRun, PreparedCell]]:
    """Return every cell the evidence depends on: the displayed ones, then the deciding ones.

    A value filter or a response sort reads one response's cell on every candidate run,
    and a run it leaves out today enters the page when that cell gets a value. Those
    cells are pinned for the whole cohort, displayed or not.
    """
    pinned = [
        (row, cell)
        for row in study.rows
        for cell in row.cells
        if response_ids is None or cell.response_id in response_ids
    ]
    seen = {(row.id, cell.response_id) for row, cell in pinned}
    deciding = _deciding_responses(study.selection)
    pinned.extend(
        (row, cell)
        for row in cohort.rows
        for cell in row.cells
        if cell.response_id in deciding and (row.id, cell.response_id) not in seen
    )
    return pinned


def _frozen_cells(pinned: list[tuple[PreparedRun, PreparedCell]]) -> list[FrozenCell]:
    """Freeze every pinned cell, computed or empty, with the matrix's own judgement."""
    return [
        FrozenCell(
            response_id=cell.response_id,
            run_id=row.id,
            analysis_result_id=cell.analysis_result_id,
            reasons=frozenset(cell.freshness_reasons),
        )
        for row, cell in pinned
    ]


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
    return edges + _response_edges(study.experiment_id, pinned)


def _response_edges(
    experiment_id: UUID, pinned: list[tuple[PreparedRun, PreparedCell]]
) -> list[dict]:
    edges = []
    for row, cell in pinned:
        if (
            cell.analysis_run_id is None
            or cell.analysis_result_id is None
            or cell.run_data_revision is None
            or cell.catalogue_epoch is None
        ):
            continue
        edges.append(
            {
                "edge_kind": ArtifactEdgeKind.RESPONSE_RESULT.value,
                "experiment_id": experiment_id,
                "response_id": cell.response_id,
                "spec_version_id": cell.spec_version_id,
                "analysis_run_id": cell.analysis_run_id,
                "analysis_result_id": cell.analysis_result_id,
                "scientific_input_manifest_id": cell.input_manifest_id,
                "run_id": row.id,
                "data_revision": int(cell.run_data_revision),
                "catalogue_epoch": int(cell.catalogue_epoch),
            }
        )
    return edges


def _uncomputed_cells(cells: list[FrozenCell]) -> list[dict]:
    """Name every cell that had no result, grouped by response in display order."""
    runs: dict[UUID, list[str]] = {}
    for cell in cells:
        if cell.analysis_result_id is None:
            runs.setdefault(cell.response_id, []).append(str(cell.run_id))
    return [
        {"response_id": str(response_id), "run_ids": run_ids}
        for response_id, run_ids in runs.items()
    ]


def _prepared_manifest(study: PreparedStudy, cells: list[FrozenCell]) -> dict:
    return {
        "manifest_kind": ArtifactManifestKind.PREPARED_STUDY.value,
        "selection": {
            "schema_version": 1,
            "experiment_id": str(study.experiment_id),
            "selection": study.selection.model_dump(mode="json"),
            "resolved_run_ids": [str(run_id) for run_id in study.resolved_run_ids],
            "cohort_complete": study.cohort_complete,
            "uncomputed_cells": _uncomputed_cells(cells),
        },
        "catalog_fingerprint": None,
        "catalogue_epoch": int(study.catalogue_epoch),
        "discovered_series_count": None,
        "original_point_count": None,
        "retained_point_count": None,
        "reduction_algorithm": None,
        "reduction_version": None,
    }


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
    pinned = _pinned_cells(study, cohort, None)
    cells = _frozen_cells(pinned)
    return (
        payload.model_dump(mode="json"),
        _prepared_edges(db, workspace_id, study, pinned),
        _prepared_manifest(study, cells),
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


@dataclass(frozen=True)
class _KpiScope:
    """The candidates, eligible entries and exclusions one declared KPI scope covers."""

    candidate_count: int
    entries: tuple[tuple[PreparedRun, PreparedCell], ...]
    exclusions: dict[str, int]


def _kpi_scope(study: PreparedStudy, response_id: UUID, spec: KpiSpec) -> _KpiScope:
    """Return the KPI's candidates, eligible entries and exclusions by block and role."""
    candidates, entries, excluded = 0, [], Counter()
    for row in study.rows:
        for cell in row.cells:
            if cell.response_id != response_id:
                continue
            block = row.unit.block_label if row.unit is not None else None
            role = row.unit.sample_role if row.unit is not None else None
            if spec.block_label is not None and block != spec.block_label:
                continue
            if spec.sample_role is not None and role != spec.sample_role:
                continue
            candidates += 1
            reason = summary_exclusion(row, cell)
            if reason is None:
                entries.append((row, cell))
            else:
                excluded[reason] += 1
    return _KpiScope(candidates, tuple(entries), dict(sorted(excluded.items())))


_RANGE_FIELDS = {
    "below_range_count": "below",
    "within_range_count": "within",
    "above_range_count": "above",
}


def _kpi_value(summary: ResponseSummary, spec: KpiSpec, scope: _KpiScope) -> float | None:
    """Read the named statistic out of the summary, or count the scope it is declared over.

    Raises:
        ArtifactPreparationError: The declared block is not one this study reports, or
            the named range accounting is unavailable for it.
    """
    if spec.statistic == "candidate_count":
        return float(scope.candidate_count)
    if spec.statistic == "eligible_count":
        return float(len(scope.entries))
    cohort = (
        summary.overall
        if spec.block_label is None
        else next((item for item in summary.blocks if item.block_label == spec.block_label), None)
    )
    if cohort is None:
        raise ArtifactPreparationError("artifact_kpi_block_not_present")
    if spec.statistic in _RANGE_FIELDS:
        if cohort.range_counts is None:
            raise ArtifactPreparationError("artifact_kpi_range_unavailable")
        return float(getattr(cohort.range_counts, _RANGE_FIELDS[spec.statistic]))
    statistics = cohort.statistics
    if spec.sample_role is not None:
        roles = [item for item in cohort.roles if item.sample_role == spec.sample_role]
        statistics = roles[0].statistics if roles else None
    if statistics is None:
        return None
    value = getattr(statistics, spec.statistic)
    return None if value is None else float(value)


def _prepare_kpi(
    db: Session, actor: Principal, spec: KpiSpec
) -> tuple[dict, list[dict], dict, dict]:
    workspace_id = active_workspace(actor).id
    study, cohort = build_prepared_study_and_cohort(db, actor, spec.query)
    summary, response = _summary_for(study, spec.response_id)
    scope = _kpi_scope(study, spec.response_id, spec)
    value = _kpi_value(summary, spec, scope)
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
    pinned = _pinned_cells(study, cohort, {spec.response_id})
    cells = _frozen_cells(pinned)
    manifest = _prepared_manifest(study, cells)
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


def _prepare_effects(
    db: Session, actor: Principal, spec: EffectsSpec
) -> tuple[dict, list[dict], dict, dict]:
    workspace_id = active_workspace(actor).id
    selection = PreparedSelection(response_ids=[spec.response_id])
    consumed: set[UUID] = set()
    effects, study = read_study_effects(
        db, workspace_id, spec.experiment_id, selection, consumed_runs=consumed
    )
    (response,) = effects.responses
    if response.outcome == "withheld":
        raise Refusal(
            RefusalKind.CONFLICT,
            "artifact_effects_results_not_current",
            message="The response's results must be current before saving Effects.",
            headers=NO_STORE,
        )
    assert response.analysis_plan_revision is not None and response.convention_version is not None
    payload = EffectsPreviewPayload(
        kind="effects:v1",
        response=response,
        analysis_plan_revision=response.analysis_plan_revision,
        convention_version=response.convention_version,
        model_version=effects.model_version,
        inputs_digest=response.inputs_digest,
    )
    response_ids = {response.response_id}
    if isinstance(response.fit, EffectsFit):
        response_ids.update(
            limit.response_id for candidate in response.fit.candidates for limit in candidate.limits
        )
    pinned = [
        (row, cell)
        for row in study.rows
        if row.id in consumed
        for cell in row.cells
        if cell.response_id in response_ids
    ]
    cells = _frozen_cells(pinned)
    edges = [
        {
            "edge_kind": ArtifactEdgeKind.EFFECTS_CAPTURE.value,
            "experiment_id": study.experiment_id,
            "response_id": spec.response_id,
        },
        {
            "edge_kind": ArtifactEdgeKind.EXPERIMENT.value,
            "experiment_id": study.experiment_id,
            "context_revision": int(study.context_revision),
        },
        *_response_edges(study.experiment_id, pinned),
    ]
    return (
        payload.model_dump(mode="json"),
        edges,
        _prepared_manifest(
            study.model_copy(update={"selection": selection})
            if not isinstance(response.fit, EffectsFit) or not response.fit.candidates
            else study,
            cells,
        ),
        {"warnings": [], "cells": cells, "effects": effects},
    )


def bind_effects_capture(db: Session, prepared: PreparedArtifact) -> PreparedArtifact:
    """Retain the fenced Effects outcome and bind the original capture to its evidence."""
    effects = prepared.effects
    assert effects is not None
    (response,) = effects.responses
    experiment = db.get_one(Experiment, effects.experiment_id)
    capture_id = capture_effects(db, experiment, effects, "artifact")[response.response_id]
    capture = db.get_one(ExperimentEffectsCapture, capture_id)
    edges = (dict(prepared.edges[0], capture_id=capture_id), *prepared.edges[1:])
    frozen, size = _checked_payload(
        {
            **prepared.payload,
            "capture_id": str(capture_id),
            "cause": capture.cause,
            "model_version": capture.model_version,
        }
    )
    return replace(
        prepared,
        payload=frozen,
        payload_bytes=size,
        payload_hash=payload_digest(frozen),
        edges=edges,
        input_vector_hash=_input_vector_hash(edges, prepared.selection),
    )


def _prepare_markdown(
    db: Session, actor: Principal, spec: MarkdownSpec
) -> tuple[dict, list[dict], dict, dict]:
    """Freeze every citation to the exact materialization the author wrote against."""
    narrative_bytes = len(
        canonical_bytes([block.model_dump(mode="json") for block in spec.blocks], ARTIFACT_V1)
    )
    if narrative_bytes > NARRATIVE_BYTES:
        raise ArtifactPreparationError("artifact_narrative_too_large", status=413)
    cited: list[UUID] = []
    labels: dict[UUID, str | None] = {}
    for block in spec.blocks:
        for node in _inline_nodes(block):
            if node.type == "citation" and node.materialization_id not in labels:
                cited.append(node.materialization_id)
                labels[node.materialization_id] = node.label
    workspace_id = active_workspace(actor).id
    rows = (
        db.execute(
            select(ArtifactMaterialization)
            .where(
                ArtifactMaterialization.id.in_(cited),
                ArtifactMaterialization.workspace_id == workspace_id,
            )
            .order_by(ArtifactMaterialization.id)
        )
        .scalars()
        .all()
        if cited
        else []
    )
    found = {row.id: row for row in rows}
    if set(found) != set(cited):
        raise HTTPException(404, detail={"code": "not_found"}, headers=NO_STORE)
    citations = [
        ResolvedCitation(
            materialization_id=identity,
            artifact_id=found[identity].artifact_id,
            version_id=found[identity].version_id,
            label=labels[identity],
            payload_hash=found[identity].payload_hash,
        )
        for identity in cited
    ]
    payload = MarkdownPayload(
        kind="markdown:v1",
        blocks=list(spec.blocks),
        citations=citations,
        narrative_bytes=narrative_bytes,
    )
    edges = [
        {
            "edge_kind": ArtifactEdgeKind.MATERIALIZATION.value,
            "materialization_id": citation.materialization_id,
            "digest": citation.payload_hash,
        }
        for citation in citations
    ]
    manifest = {
        "manifest_kind": ArtifactManifestKind.CITATIONS.value,
        "selection": {
            "schema_version": 1,
            "cited_materialization_ids": [
                str(citation.materialization_id) for citation in citations
            ],
        },
        "catalog_fingerprint": None,
        "catalogue_epoch": None,
        "discovered_series_count": None,
        "original_point_count": None,
        "retained_point_count": None,
        "reduction_algorithm": None,
        "reduction_version": None,
    }
    return payload.model_dump(mode="json"), edges, manifest, {"warnings": []}


def _inline_nodes(block: NarrativeBlock) -> list[NarrativeInline]:
    if block.type == "list":
        return [node for item in block.items for node in item]
    return list(block.content)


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
            for node in _inline_nodes(block)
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


def _edge_identity(edge: dict) -> dict:
    """Return one edge's ordered identity, dropping the columns its kind leaves null."""
    return {key: value for key, value in sorted(edge.items()) if value is not None}


def _input_vector_hash(edges: tuple[dict, ...], selection: dict) -> str:
    return input_vector_digest(
        [_edge_identity(edge) for edge in edges] + selection.get("uncomputed_cells", [])
    )


def _checked_payload(payload: dict) -> tuple[dict, int]:
    frozen = canonical_object(payload, ARTIFACT_V1)
    size = len(canonical_bytes(frozen, ARTIFACT_V1))
    if size > PAYLOAD_BYTES:
        raise ArtifactPreparationError("artifact_payload_too_large", status=413)
    return frozen, size


def prepare_artifact(
    db: Session,
    actor: Principal,
    spec: ArtifactSpec,
    *,
    expected_capture: CompareCapture | None = None,
) -> PreparedArtifact:
    """Prepare one definition under the caller's bounded scientific snapshot.

    The evidence is refused above the same byte ceiling a typed query refuses at, so a
    preview never returns a body the equivalent query would refuse and a command never
    reaches the column check with an oversized payload.

    Raises:
        HTTPException: The selection exceeded a shared ceiling, produced evidence past
            the payload ceiling (413), named a hidden object, or the kind's own
            preconditions were not met.
        ExperimentRefused: The prepared study refused the selection.
    """
    match spec:
        case TimeseriesSpec():
            payload, edges, manifest, extra = prepare_timeseries(db, actor, spec, expected_capture)
        case ResponseTableSpec():
            payload, edges, manifest, extra = _prepare_response_table(db, actor, spec)
        case KpiSpec():
            payload, edges, manifest, extra = _prepare_kpi(db, actor, spec)
        case MarkdownSpec():
            payload, edges, manifest, extra = _prepare_markdown(db, actor, spec)
        case EffectsSpec():
            payload, edges, manifest, extra = _prepare_effects(db, actor, spec)
    ordered = tuple({**edge, "ordinal": index} for index, edge in enumerate(edges))
    canonical_payload, size = _checked_payload(payload)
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
        input_vector_hash=_input_vector_hash(ordered, manifest["selection"]),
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
