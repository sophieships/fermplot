"""Artifact reads, freshness checks, and fenced evidence publication.

Publication prepares evidence in a scientific snapshot, then re-reads frozen inputs
under canonical-order row locks and raises ``InputsChanged`` on drift before writing.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.auth import active_workspace, workspace_not_found
from app.core.artifact_vocabulary import DataState, DataStateReason, RenderState
from app.core.clock import utc_now
from app.core.digests import ARTIFACT_V1, CanonicalizationError, canonical_bytes, dedup_key
from app.core.listing import after_cursor, encode_cursor, keyset_page, search_keyset
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.db.database import engine, scientific_read_session
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Artifact,
    ArtifactDependency,
    ArtifactEdgeKind,
    ArtifactInputManifest,
    ArtifactMaterialization,
    ArtifactVersion,
    AuditAction,
    Experiment,
    ExperimentResponseDefinition,
    ExperimentResponseSpecVersion,
    Run,
    TargetType,
)
from app.schemas.artifacts import (
    SUPPORTED_PAYLOAD_BUILDS,
    SUPPORTED_RENDERER_PROFILES,
    ArtifactDetail,
    ArtifactFreshness,
    ArtifactManifestRead,
    ArtifactMaterializationRead,
    ArtifactPage,
    ArtifactPayload,
    ArtifactRead,
    ArtifactSpec,
    ArtifactVersionPage,
    ArtifactVersionRead,
    read_artifact_spec,
)
from app.schemas.auth import Principal
from app.schemas.scientific_queries import CompareCapture
from app.services.artifact_catalogue import definition_scope
from app.services.artifact_choices import read_artifact_choices
from app.services.artifact_effects import bind_effects_capture
from app.services.artifact_errors import CompareCaptureChanged
from app.services.artifact_input_pins import (
    CatalogueScope,
    CatalogueUnits,
    Cell,
    ComparisonPins,
    ConditionKeys,
    Edges,
    EffectsCohort,
    EffectsRevision,
    FrozenEdge,
    catalogue_scope_pins,
    condition_pin,
    dependency_read,
    effects_cohort,
    effects_revisions,
    frozen_edge,
    read_edges,
    read_manifest_pins,
)
from app.services.artifact_kinds import prepare_artifact, render_artifact
from app.services.artifact_preparation import PreparedArtifact
from app.services.artifact_timeseries import read_series_conditions
from app.services.attribution import artifact_attribution
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.command_transactions import InputsChanged
from app.services.initiating_authority import initiating_authority_fields
from app.services.pilot_plan_selection import active_plan
from app.services.response_dependencies import (
    CurrentCellInputs,
    CurrentResponseDigests,
    PublishedResult,
    published_results,
    stale_reasons,
)
from app.services.response_input_digests import ResponseInputDigests
from app.services.response_spec_versions import latest_spec_versions
from app.services.scientific_catalog import (
    adopted_units,
    locked_catalog_epoch,
    read_catalog_epoch,
    run_data_catalog_fingerprint,
)

# Freshness is computed, not indexed: bound scanned rows per request to avoid full-workspace scans.
FRESHNESS_SCAN_LIMIT = 500
FRESHNESS_WINDOW = 100


def visible_artifact(
    db: Session, workspace_id: UUID, artifact_id: UUID, *, lock: bool = False
) -> Artifact:
    """Return a workspace-owned artifact or raise 404.

    With ``lock=True``, takes ``FOR UPDATE`` with ``populate_existing=True`` so callers
    checking ``If-Match`` see the committed revision rather than a pre-lock session copy.

    Raises:
        HTTPException: 404 when the artifact is absent, hidden, or foreign.
    """
    statement = select(Artifact).where(
        Artifact.id == artifact_id, Artifact.workspace_id == workspace_id
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    artifact = db.scalar(statement)
    if artifact is None:
        raise workspace_not_found()
    return artifact


@dataclass(frozen=True)
class ActiveSpec:
    id: UUID
    version: int
    method: str


@dataclass(frozen=True)
class InputVector:
    """Current identities of inputs consumed by one or more materializations.

    ``results`` maps ``(response_id, run_id)`` to the currently published result;
    ``uncomputed`` maps ``manifest_id`` to cells that had no result when pinned;
    ``comparisons`` maps it to the pins of a treatment comparison.
    """

    run_revisions: dict[UUID, int]
    archived_runs: frozenset[UUID]
    experiment_revisions: dict[UUID, int]
    archived_experiments: frozenset[UUID]
    active_effects: dict[UUID, EffectsRevision]
    captured_effects: dict[UUID, EffectsRevision]
    effects_cohorts: dict[UUID, EffectsCohort]
    active_specs: dict[UUID, ActiveSpec]
    retired_responses: frozenset[UUID]
    archived_citations: frozenset[UUID]
    catalogue_epoch: int
    catalogue_units: dict[UUID, CatalogueUnits]
    catalogue_scopes: dict[CatalogueScope, str | None]
    result_digests: dict[Cell, ResponseInputDigests]
    results: dict[Cell, PublishedResult]
    uncomputed: dict[UUID, tuple[Cell, ...]]
    condition_pins: dict[UUID, ConditionKeys]
    condition_keys: ConditionKeys
    unlocked_condition_runs: set[str]
    comparisons: dict[UUID, ComparisonPins]
    adopted_units: dict[str, str]


def _pinned(edges: Edges, attribute: str, also: Sequence[UUID] = ()) -> list[UUID]:
    pinned = {getattr(edge, attribute) for edge in edges if getattr(edge, attribute)}
    return sorted(pinned.union(also), key=str)


def read_input_vector(
    db: Session,
    workspace_id: UUID,
    edges: Edges,
    *,
    lock: bool = False,
    lock_plan: bool = False,
) -> InputVector:
    """Read current identities for every pinned input.

    With lock=True, lock studies before runs to match condition and membership writers.
    Include the current homes of runs with condition pins, then lock response definitions
    and versions. With lock_plan=True, or for a comparison that pins unit adoptions, lock
    the active plan next, because switching it leaves the catalog epoch unchanged. Take the
    catalog epoch lock last.

    Raises:
        InputsChanged: When ``lock=True`` and the catalog epoch changed during the read.
    """
    uncomputed, condition_pins, catalogue_units, cohorts, comparisons = read_manifest_pins(
        db, workspace_id, edges
    )
    condition_runs = {
        edge.run_id
        for edge in edges
        if edge.edge_kind == "run"
        and edge.run_id is not None
        and condition_pin(edge, condition_pins) is not None
    }
    empty = [cell for cells in uncomputed.values() for cell in cells]
    runs = _pinned(edges, "run_id", [run_id for _, run_id in empty])
    members = {
        run_id
        for edge in edges
        if edge.edge_kind == "effects_capture"
        for run_id in effects_cohort(edge, cohorts).runs
    }.union(runs)
    experiments = set(_pinned(edges, "experiment_id"))
    if lock and condition_runs:
        homes = db.scalars(
            select(Run.experiment_id).where(
                Run.id.in_(condition_runs), Run.workspace_id == workspace_id
            )
        )
        experiments.update(home for home in homes if home is not None)
    responses = _pinned(edges, "response_id", [response_id for response_id, _ in empty])
    citations = _pinned(edges, "materialization_id")
    run_statement = (
        select(Run.id, Run.data_revision, Run.status, Run.experiment_id)
        .where(Run.id.in_(members), Run.workspace_id == workspace_id)
        .order_by(Run.id)
    )
    experiment_statement = (
        select(Experiment.id, Experiment.context_revision, Experiment.status)
        .where(Experiment.id.in_(experiments), Experiment.workspace_id == workspace_id)
        .order_by(Experiment.id)
    )
    if lock:
        run_statement = run_statement.with_for_update(read=True)
        experiment_statement = experiment_statement.with_for_update(read=True)
    experiment_rows = db.execute(experiment_statement).all() if experiments else []
    run_rows = db.execute(run_statement).all() if members else []
    unlocked = {
        run_id
        for run_id, _, _, home in run_rows
        if lock and run_id in condition_runs and home is not None and home not in experiments
    }
    conditions = read_series_conditions(db, workspace_id, condition_runs - unlocked)
    active: dict[UUID, ActiveSpec] = {}
    retired: set[UUID] = set()
    plan = None
    results: dict[Cell, PublishedResult] = {}
    if responses:
        newest = latest_spec_versions(responses).subquery()
        response_statement = (
            select(
                ExperimentResponseSpecVersion.response_id,
                ExperimentResponseSpecVersion.id,
                ExperimentResponseSpecVersion.version,
                ExperimentResponseSpecVersion.method,
                ExperimentResponseDefinition.retired_at,
            )
            .join(newest, newest.c.id == ExperimentResponseSpecVersion.id)
            .join(
                ExperimentResponseDefinition,
                ExperimentResponseDefinition.id == ExperimentResponseSpecVersion.response_id,
            )
            .where(ExperimentResponseDefinition.workspace_id == workspace_id)
            .order_by(ExperimentResponseSpecVersion.response_id)
        )
        if lock:
            response_statement = response_statement.with_for_update(
                read=True,
                of=[ExperimentResponseSpecVersion, ExperimentResponseDefinition],
            )
        rows = db.execute(response_statement).all()
        for response_id, spec_version_id, version, method, retired_at in rows:
            active[response_id] = ActiveSpec(spec_version_id, version, method)
            if retired_at is not None:
                retired.add(response_id)
        plan = active_plan(db)
        results = published_results(db, workspace_id, responses, runs)
    archived_citations: set[UUID] = set()
    if citations:
        archived_citations = set(
            db.scalars(
                select(ArtifactMaterialization.id)
                .join(Artifact, Artifact.id == ArtifactMaterialization.artifact_id)
                .where(
                    ArtifactMaterialization.id.in_(citations),
                    ArtifactMaterialization.workspace_id == workspace_id,
                    Artifact.state == "archived",
                )
                .order_by(ArtifactMaterialization.id)
            ).all()
        )
    active_effects, captured_effects = effects_revisions(db, workspace_id, edges)
    pins_adoptions = any(pins.unit_adoptions for pins in comparisons.values())
    if lock_plan or (lock and pins_adoptions):
        active_plan(db, lock=True)
    epoch = read_catalog_epoch(db)
    digests = CurrentResponseDigests(
        db, epoch, plan.registration.id if plan else None, plan.registration.plan if plan else None
    )
    result_digests = {cell: digests.inputs(result.consumed) for cell, result in results.items()}
    scopes = {key for edge in edges for key, _ in catalogue_scope_pins(edge, catalogue_units)}
    catalogue_scopes = {
        (metric_id, units): digests.catalogue.metric_scope(UUID(metric_id), map(UUID, units))
        for metric_id, units in scopes
    }
    if lock and locked_catalog_epoch(db) != epoch:
        raise InputsChanged()
    return InputVector(
        run_revisions={row[0]: int(row[1]) for row in run_rows},
        archived_runs=frozenset(row[0] for row in run_rows if row[2] == ARCHIVED_RUN_STATUS),
        experiment_revisions={row[0]: int(row[1]) for row in experiment_rows},
        archived_experiments=frozenset(row[0] for row in experiment_rows if row[2] == "archived"),
        active_effects=active_effects,
        captured_effects=captured_effects,
        effects_cohorts=cohorts,
        active_specs=active,
        retired_responses=frozenset(retired),
        archived_citations=frozenset(archived_citations),
        catalogue_epoch=epoch,
        catalogue_units=catalogue_units,
        catalogue_scopes=catalogue_scopes,
        result_digests=result_digests,
        results=results,
        uncomputed=uncomputed,
        condition_pins=condition_pins,
        condition_keys={str(run_id): value.key for run_id, value in conditions.items()},
        unlocked_condition_runs={str(run_id) for run_id in unlocked},
        comparisons=comparisons,
        adopted_units=adopted_units(db) if pins_adoptions else {},
    )


def cell_reasons(
    current: InputVector, response_id: UUID, run_id: UUID, analysis_result_id: UUID | None
) -> set[DataStateReason]:
    """Return staleness reasons for one pinned response cell.

    Pass ``analysis_result_id=None`` for a cell that had no result when pinned; any
    different or newly published result returns ``{"result_changed"}``.
    """
    if response_id in current.retired_responses:
        return {"source_removed"}
    published = current.results.get((response_id, run_id))
    if (published.analysis_result_id if published else None) != analysis_result_id:
        return {"result_changed"}
    if published is None:
        return set()
    active = current.active_specs.get(response_id)
    return set(
        stale_reasons(
            published.consumed,
            CurrentCellInputs(
                spec_version_id=active.id if active else None,
                spec_version=active.version if active else None,
                method=active.method if active else None,
                run_data_revision=current.run_revisions.get(run_id),
                input_digests=current.result_digests[response_id, run_id],
            ),
        )
    )


def compare_input_vector(
    edges: Edges, current: InputVector
) -> tuple[DataState, list[DataStateReason]]:
    reasons: set[DataStateReason] = set()
    unavailable = False
    for edge in edges:
        if edge.edge_kind == "run":
            if edge.run_id in current.archived_runs:
                unavailable = True
                reasons.add("run_archived")
            elif current.run_revisions.get(edge.run_id) != edge.data_revision:
                reasons.add("run_changed")
            if (pin := condition_pin(edge, current.condition_pins)) is not None:
                run, key = pin
                if run in current.unlocked_condition_runs or current.condition_keys.get(run) != key:
                    reasons.add("condition_changed")
            if edge.catalogue_scopes is not None:
                if any(
                    current.catalogue_scopes[key] != digest
                    for key, digest in catalogue_scope_pins(edge, current.catalogue_units)
                ):
                    reasons.add("catalogue_changed")
            elif (
                edge.catalogue_epoch is not None and edge.catalogue_epoch != current.catalogue_epoch
            ):
                reasons.add("catalogue_changed")
        elif edge.edge_kind == "experiment" and edge.manifest_id not in current.condition_pins:
            if edge.experiment_id in current.archived_experiments:
                unavailable = True
                reasons.add("experiment_archived")
            elif current.experiment_revisions.get(edge.experiment_id) != edge.context_revision:
                reasons.add("context_changed")
        elif (
            edge.edge_kind == "response_result"
            and edge.response_id is not None
            and edge.run_id is not None
        ):
            reasons |= cell_reasons(current, edge.response_id, edge.run_id, edge.analysis_result_id)
        elif edge.edge_kind == "effects_capture":
            if isinstance(edge, FrozenEdge):
                assert edge.effects is not None
                pinned = edge.effects
            else:
                assert edge.capture_id is not None
                pinned = current.captured_effects[edge.capture_id]
            live = current.active_effects.get(edge.experiment_id)
            if live is None or live.plan_revision != pinned.plan_revision:
                reasons.add("analysis_plan_changed")
            if (
                live is not None
                and pinned.model_version is not None
                and live.model_version != pinned.model_version
            ):
                reasons.add("method_changed")
            cohort = effects_cohort(edge, current.effects_cohorts)
            archived = cohort.runs & current.archived_runs
            if archived - cohort.archived:
                reasons.add("run_archived")
            if cohort.archived - archived:
                reasons.add("context_changed")
            if edge.response_id in current.retired_responses:
                reasons.add("source_removed")
        elif edge.edge_kind == "materialization" and edge.materialization_id in (
            current.archived_citations
        ):
            unavailable = True
            reasons.add("citation_removed")
    for manifest_id in {edge.manifest_id for edge in edges}:
        for response_id, run_id in current.uncomputed.get(manifest_id, ()):
            reasons |= cell_reasons(current, response_id, run_id, None)
        if comparison := current.comparisons.get(manifest_id):
            reasons |= comparison.changes(current.adopted_units)
    if unavailable or "source_removed" in reasons:
        return "unavailable", sorted(reasons)
    return ("stale" if reasons else "fresh"), sorted(reasons)


_PAYLOADS = TypeAdapter(ArtifactPayload)


def supported_payload(materialization: ArtifactMaterialization) -> ArtifactPayload | None:
    """Return the validated payload only when this build can render it."""
    if (
        materialization.renderer_profile not in SUPPORTED_RENDERER_PROFILES
        or materialization.renderer_build not in SUPPORTED_PAYLOAD_BUILDS
    ):
        return None
    try:
        return _PAYLOADS.validate_json(canonical_bytes(materialization.payload, ARTIFACT_V1))
    except (ValidationError, CanonicalizationError):
        return None


def _render_state(materialization: ArtifactMaterialization) -> RenderState:
    return "supported" if supported_payload(materialization) is not None else "unsupported"


def _materialization_freshness(
    db: Session,
    workspace_id: UUID,
    artifact: Artifact,
    materialization: ArtifactMaterialization,
    edges: list[ArtifactDependency],
    render_state: RenderState,
) -> ArtifactFreshness:
    data_state, reasons = compare_input_vector(edges, read_input_vector(db, workspace_id, edges))
    return ArtifactFreshness(
        data_state=data_state,
        definition_state=(
            "current" if materialization.version_id == artifact.head_version_id else "older_version"
        ),
        render_state=render_state,
        reasons=reasons,
    )


def _artifact_read(
    artifact: Artifact,
    freshness_of: ArtifactFreshness | None,
    head_spec: dict[str, object] | None,
) -> ArtifactRead:
    return ArtifactRead(
        id=artifact.id,
        kind=artifact.kind,
        title=artifact.title,
        state=artifact.state,
        record_revision=artifact.record_revision,
        version_count=artifact.version_count,
        head_version_id=artifact.head_version_id,
        head_materialization_id=artifact.head_materialization_id,
        creator=artifact_attribution(artifact),
        created_at=artifact.created_at,
        archived_at=artifact.archived_at,
        freshness=freshness_of,
        scope=None if head_spec is None else definition_scope(head_spec),
    )


def _head_specs(db: Session, artifacts: Sequence[Artifact]) -> dict[UUID, dict[str, object]]:
    heads = [row.head_version_id for row in artifacts if row.head_version_id is not None]
    if not heads:
        return {}
    return {
        artifact_id: spec
        for artifact_id, spec in db.execute(
            select(ArtifactVersion.artifact_id, ArtifactVersion.spec).where(
                ArtifactVersion.id.in_(heads)
            )
        ).all()
    }


def freshness_of_many(
    db: Session,
    workspace_id: UUID,
    pairs: Sequence[tuple[Artifact, ArtifactMaterialization]],
) -> dict[UUID, ArtifactFreshness]:
    """Compute freshness for multiple materializations in one batched input-vector read.

    Returns a mapping keyed by materialization ID.
    """
    if not pairs:
        return {}
    edges = list(
        db.scalars(
            select(ArtifactDependency)
            .where(ArtifactDependency.manifest_id.in_({row.input_manifest_id for _, row in pairs}))
            .order_by(ArtifactDependency.manifest_id, ArtifactDependency.ordinal)
        ).all()
    )
    grouped: dict[UUID, list[ArtifactDependency]] = defaultdict(list)
    for edge in edges:
        grouped[edge.manifest_id].append(edge)
    current = read_input_vector(db, workspace_id, edges)
    return {
        row.id: ArtifactFreshness(
            data_state=state,
            definition_state=(
                "current" if row.version_id == artifact.head_version_id else "older_version"
            ),
            render_state=_render_state(row),
            reasons=reasons,
        )
        for artifact, row in pairs
        for state, reasons in [compare_input_vector(grouped[row.input_manifest_id], current)]
    }


def page_freshness(
    db: Session, workspace_id: UUID, artifacts: list[Artifact]
) -> dict[UUID, ArtifactFreshness]:
    """Compute head freshness keyed by artifact ID, omitting artifacts without a head."""
    heads = {
        artifact.head_materialization_id: artifact
        for artifact in artifacts
        if artifact.head_materialization_id is not None
    }
    if not heads:
        return {}
    rows = list(
        db.scalars(
            select(ArtifactMaterialization).where(ArtifactMaterialization.id.in_(heads))
        ).all()
    )
    reported = freshness_of_many(db, workspace_id, [(heads[row.id], row) for row in rows])
    return {heads[row.id].id: reported[row.id] for row in rows}


def _version_read(version: ArtifactVersion) -> ArtifactVersionRead:
    return ArtifactVersionRead(
        id=version.id,
        artifact_id=version.artifact_id,
        kind=version.kind,
        version_number=version.version_number,
        title=version.title,
        definition_hash=version.definition_hash,
        spec=read_artifact_spec(version.spec),
        author=artifact_attribution(version),
        created_at=version.created_at,
    )


def _materialization_read(
    db: Session, workspace_id: UUID, artifact: Artifact, row: ArtifactMaterialization
) -> ArtifactMaterializationRead:
    manifest = db.get_one(ArtifactInputManifest, row.input_manifest_id)
    edges = read_edges(db, row.input_manifest_id)
    payload = supported_payload(row)
    return ArtifactMaterializationRead(
        id=row.id,
        artifact_id=row.artifact_id,
        version_id=row.version_id,
        payload=row.payload,
        payload_bytes=row.payload_bytes,
        payload_hash=row.payload_hash,
        presentation_hash=row.presentation_hash,
        input_vector_hash=row.input_vector_hash,
        warnings=row.warnings,
        renderer_profile=row.renderer_profile,
        renderer_build=row.renderer_build,
        captured_at=row.captured_at,
        created_at=row.created_at,
        input_manifest=ArtifactManifestRead(
            id=manifest.id,
            manifest_kind=manifest.manifest_kind,
            root_sha256=manifest.root_sha256,
            selection=manifest.selection,
            catalog_fingerprint=manifest.catalog_fingerprint,
            catalogue_epoch=manifest.catalogue_epoch,
            discovered_series_count=manifest.discovered_series_count,
            original_point_count=manifest.original_point_count,
            retained_point_count=manifest.retained_point_count,
            reduction_algorithm=manifest.reduction_algorithm,
            reduction_version=manifest.reduction_version,
            dependencies=[dependency_read(edge) for edge in edges],
        ),
        freshness=_materialization_freshness(
            db, workspace_id, artifact, row, edges, "supported" if payload else "unsupported"
        ),
        choice_evidence=read_artifact_choices(db, workspace_id, payload, edges),
    )


def read_artifacts(
    db: Session,
    actor: Principal,
    *,
    limit: int,
    cursor: str | None,
    state: str | None,
    search: str | None,
    kind: str | None = None,
    data_state: str | None = None,
) -> ArtifactPage:
    """List workspace artifacts newest first with filter-scoped keyset pagination.

    When ``data_state`` is set, scans at most ``FRESHNESS_SCAN_LIMIT`` rows per call
    and returns a cursor at the last examined row so callers can continue scanning.
    """
    workspace_id = active_workspace(actor).id
    scope = f"artifacts:{workspace_id}:{state or 'all'}:{kind or 'all'}:{data_state or 'all'}"
    statement = select(Artifact).where(Artifact.workspace_id == workspace_id)
    if state is not None:
        statement = statement.where(Artifact.state == state)
    if kind is not None:
        statement = statement.where(Artifact.kind == kind)
    statement, scope = search_keyset(statement, scope, Artifact.title, search)
    key = {"moment": Artifact.created_at, "identity": Artifact.id}
    if data_state is None:
        page, next_cursor = keyset_page(
            db, statement, scope=scope, cursor=cursor, limit=limit, **key
        )
        reported = page_freshness(db, workspace_id, page)
    else:
        page, reported, last = _matching_freshness(
            db,
            workspace_id,
            after_cursor(statement, scope, cursor, **key),
            limit=limit,
            data_state=data_state,
        )
        next_cursor = None if last is None else encode_cursor(scope, last.created_at, last.id)
    specs = _head_specs(db, page)
    return ArtifactPage(
        items=[_artifact_read(row, reported.get(row.id), specs.get(row.id)) for row in page],
        next_cursor=next_cursor,
    )


def _matching_freshness(
    db: Session,
    workspace_id: UUID,
    statement: Select[Artifact],
    *,
    limit: int,
    data_state: str,
) -> tuple[list[Artifact], dict[UUID, ArtifactFreshness], Artifact | None]:
    page: list[Artifact] = []
    reported: dict[UUID, ArtifactFreshness] = {}
    rows: list[Artifact] = []
    examined = 0
    while examined < FRESHNESS_SCAN_LIMIT:
        window = min(FRESHNESS_SCAN_LIMIT - examined, max(limit, FRESHNESS_WINDOW))
        rows = list(db.scalars(statement.offset(examined).limit(window)).all())
        if not rows:
            return page, reported, None
        examined += len(rows)
        freshness_of = page_freshness(db, workspace_id, rows)
        for row in rows:
            reported_state = freshness_of.get(row.id)
            if reported_state is None or reported_state.data_state != data_state:
                continue
            page.append(row)
            reported[row.id] = reported_state
            if len(page) == limit:
                return page, reported, row
        if len(rows) < window:
            return page, reported, None
    return page, reported, rows[-1]


def read_artifact(db: Session, actor: Principal, artifact_id: UUID) -> ArtifactDetail:
    workspace_id = active_workspace(actor).id
    artifact = visible_artifact(db, workspace_id, artifact_id)
    version = (
        db.get(ArtifactVersion, artifact.head_version_id) if artifact.head_version_id else None
    )
    materialization = (
        _materialization_read(
            db,
            workspace_id,
            artifact,
            db.get_one(ArtifactMaterialization, artifact.head_materialization_id),
        )
        if artifact.head_materialization_id
        else None
    )
    return ArtifactDetail(
        artifact=_artifact_read(
            artifact,
            None if materialization is None else materialization.freshness,
            None if version is None else version.spec,
        ),
        head_version=None if version is None else _version_read(version),
        head_materialization=materialization,
    )


def read_versions(
    db: Session, actor: Principal, artifact_id: UUID, *, limit: int, cursor: str | None
) -> ArtifactVersionPage:
    """List an artifact's versions newest first with keyset pagination."""
    workspace_id = active_workspace(actor).id
    visible_artifact(db, workspace_id, artifact_id)
    scope = f"artifact-versions:{workspace_id}:{artifact_id}"
    statement = select(ArtifactVersion).where(
        ArtifactVersion.artifact_id == artifact_id,
        ArtifactVersion.workspace_id == workspace_id,
    )
    page, next_cursor = keyset_page(
        db,
        statement,
        scope=scope,
        cursor=cursor,
        limit=limit,
        moment=ArtifactVersion.created_at,
        identity=ArtifactVersion.id,
    )
    return ArtifactVersionPage(items=[_version_read(row) for row in page], next_cursor=next_cursor)


def read_materialization(
    db: Session, actor: Principal, materialization_id: UUID
) -> ArtifactMaterializationRead:
    workspace_id = active_workspace(actor).id
    row = db.scalar(
        select(ArtifactMaterialization).where(
            ArtifactMaterialization.id == materialization_id,
            ArtifactMaterialization.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise workspace_not_found()
    artifact = visible_artifact(db, workspace_id, row.artifact_id)
    return _materialization_read(db, workspace_id, artifact, row)


def prepare(
    actor: Principal, spec: ArtifactSpec, *, expected_capture: CompareCapture | None = None
) -> PreparedArtifact:
    """Read artifact inputs in a short read-only snapshot.

    Renders deferred Effects after the snapshot closes.

    Raises:
        HTTPException: Snapshot unavailable or the artifact kind refused the selection.
        ExperimentRefused: The prepared study refused the selection.
    """
    with scientific_read_session(engine) as snapshot:
        loaded = prepare_artifact(snapshot, actor, spec, expected_capture=expected_capture)
    return render_artifact(loaded)


def fence_prepared(
    db: Session,
    workspace_id: UUID,
    prepared: Sequence[PreparedArtifact],
    *,
    lock_plan: bool = False,
) -> None:
    """Acquire share locks across all prepared inputs and reject drift before publication.

    Lock shared inputs for the whole batch in canonical order. Publication accepts archived
    citations because their materializations are immutable. A stale cell may be published
    when its pinned result and staleness reasons still match.

    Raises:
        InputsChanged: Any non-exempt input or cell judgement changed since preparation.
    """
    cells = [cell for item in prepared for cell in item.cells]
    frozen = [
        frozen_edge(edge, item.selection, item.payload)
        for item in prepared
        for edge in item.edges
        if edge["edge_kind"] != ArtifactEdgeKind.RESPONSE_RESULT
    ]
    pinned_cells = [
        FrozenEdge(
            edge_kind=ArtifactEdgeKind.RESPONSE_RESULT,
            response_id=cell.response_id,
            run_id=cell.run_id,
        )
        for cell in cells
    ]
    current = read_input_vector(
        db, workspace_id, [*frozen, *pinned_cells], lock=True, lock_plan=lock_plan
    )
    _, reasons = compare_input_vector(frozen, current)
    if set(reasons) - {"citation_removed"} or any(
        cell_reasons(current, cell.response_id, cell.run_id, cell.analysis_result_id)
        != cell.reasons
        for cell in cells
    ):
        raise InputsChanged()


def fence_input_vector(
    db: Session,
    workspace_id: UUID,
    prepared: PreparedArtifact,
    *,
    expected_capture: CompareCapture | None = None,
) -> None:
    """Fence one prepared artifact's inputs and any comparison it was reviewed in.

    A review pins the whole catalog and the active plan, while the input edges pin only
    the plotted metrics. ``expected_capture`` is the review of a time series, whose saved
    definition drops it; a treatment comparison carries its own.

    Raises:
        CompareCaptureChanged: Inputs, catalog or active plan changed since a review.
        InputsChanged: Inputs changed and there was no review.
    """
    reviewed_catalog = (
        expected_capture.catalog_fingerprint
        if expected_capture is not None
        else prepared.reviewed_catalog
    )
    if reviewed_catalog is None:
        fence_prepared(db, workspace_id, [prepared])
        return
    try:
        fence_prepared(db, workspace_id, [prepared], lock_plan=True)
    except InputsChanged as exc:
        raise CompareCaptureChanged() from exc
    if run_data_catalog_fingerprint(db) != reviewed_catalog:
        raise CompareCaptureChanged()


def insert_materialization(
    db: Session,
    context: CommandContext,
    artifact_id: UUID,
    version: ArtifactVersion,
    prepared: PreparedArtifact,
    identity: UUID | None = None,
) -> ArtifactMaterialization:
    """Insert a materialization for ``version``, or return the existing row if deduplicated."""
    if prepared.effects is not None:
        prepared = bind_effects_capture(db, prepared)
    key = dedup_key(
        definition_hash=prepared.definition_hash,
        input_vector_hash=prepared.input_vector_hash,
        presentation_hash=prepared.presentation_hash,
        payload_hash=prepared.payload_hash,
    )
    existing = db.scalar(
        select(ArtifactMaterialization).where(
            ArtifactMaterialization.version_id == version.id,
            ArtifactMaterialization.dedup_key == key,
        )
    )
    if existing is not None:
        return existing
    manifest = ArtifactInputManifest(
        id=uuid4(),
        workspace_id=context.workspace_id,
        manifest_kind=prepared.manifest_kind,
        schema_version=1,
        root_sha256=prepared.input_vector_hash,
        selection=prepared.selection,
        catalog_fingerprint=prepared.catalog_fingerprint,
        catalogue_epoch=prepared.catalogue_epoch,
        edge_count=len(prepared.edges),
        discovered_series_count=prepared.discovered_series_count,
        original_point_count=prepared.original_point_count,
        retained_point_count=prepared.retained_point_count,
        reduction_algorithm=prepared.reduction_algorithm,
        reduction_version=prepared.reduction_version,
    )
    db.add(manifest)
    # Flush manifest before edges: SQLAlchemy UoW does not order this composite FK automatically.
    db.flush()
    db.add_all(
        ArtifactDependency(
            manifest_id=manifest.id,
            workspace_id=context.workspace_id,
            **edge,
        )
        for edge in prepared.edges
    )
    materialization = ArtifactMaterialization(
        id=identity or uuid4(),
        artifact_id=artifact_id,
        version_id=version.id,
        workspace_id=context.workspace_id,
        input_manifest_id=manifest.id,
        payload=prepared.payload,
        payload_bytes=prepared.payload_bytes,
        payload_hash=prepared.payload_hash,
        presentation_hash=prepared.presentation_hash,
        input_vector_hash=prepared.input_vector_hash,
        dedup_key=key,
        warnings=prepared.warnings,
        renderer_profile=prepared.renderer_profile,
        renderer_build=prepared.renderer_build,
        captured_at=prepared.captured_at,
    )
    db.add(materialization)
    return materialization


def _new_version(
    db: Session,
    context: CommandContext,
    artifact_id: UUID,
    spec: ArtifactSpec,
    prepared: PreparedArtifact,
    version_number: int,
    identity: UUID | None = None,
) -> ArtifactVersion:
    authority = initiating_authority_fields(context.actor)
    version = ArtifactVersion(
        id=identity or uuid4(),
        artifact_id=artifact_id,
        workspace_id=context.workspace_id,
        kind=spec.kind,
        version_number=version_number,
        title=spec.title,
        spec_schema_version=1,
        spec=spec.model_dump(mode="json"),
        definition_hash=prepared.definition_hash,
        **authority,
    )
    db.add(version)
    return version


def insert_artifact(
    db: Session, context: CommandContext, spec: ArtifactSpec, prepared: PreparedArtifact
) -> tuple[Artifact, UUID]:
    """Insert and audit a new artifact with its initial version and materialization.

    Assumes the caller already fenced ``prepared`` in this transaction; head pointers
    rely on deferrable foreign keys.
    """
    artifact_id, version_id, materialization_id = uuid4(), uuid4(), uuid4()
    artifact = Artifact(
        id=artifact_id,
        workspace_id=context.workspace_id,
        kind=spec.kind,
        title=spec.title,
        state="active",
        record_revision=1,
        version_count=1,
        head_version_id=version_id,
        head_materialization_id=materialization_id,
        **initiating_authority_fields(context.actor),
    )
    db.add(artifact)
    db.flush()
    version = _new_version(db, context, artifact_id, spec, prepared, 1, identity=version_id)
    db.flush()
    materialization = insert_materialization(
        db, context, artifact_id, version, prepared, identity=materialization_id
    )
    db.flush()
    _artifact_audit(
        db,
        context,
        AuditAction.CREATE,
        artifact,
        {
            "kind": artifact.kind,
            "version_id": str(version.id),
            "materialization_id": str(materialization.id),
            "definition_hash": version.definition_hash,
            "payload_hash": materialization.payload_hash,
        },
    )
    return artifact, materialization.id


def create_artifact(
    db: Session,
    context: CommandContext,
    spec: ArtifactSpec,
    prepared: PreparedArtifact,
    *,
    expected_capture: CompareCapture | None = None,
) -> CommandResult:
    """Fence inputs and publish a new artifact."""
    fence_input_vector(db, context.workspace_id, prepared, expected_capture=expected_capture)
    artifact, _ = insert_artifact(db, context, spec, prepared)
    return CommandResult(
        status_code=201,
        result_kind="artifact",
        result_id=artifact.id,
        record_revision=artifact.record_revision,
        context_revision=None,
    )


def _artifact_audit(
    db: Session,
    context: CommandContext,
    action: AuditAction,
    artifact: Artifact,
    after: Mapping[str, object],
) -> None:
    log_event(
        db,
        ctx=context.audit,
        action=action,
        target_type=TargetType.ARTIFACT,
        target_id=str(artifact.id),
        after=after,
        workspace_id=context.workspace_id,
        strict=True,
    )


def add_version(
    db: Session,
    context: CommandContext,
    artifact: Artifact,
    spec: ArtifactSpec,
    prepared: PreparedArtifact,
    *,
    expected_capture: CompareCapture | None = None,
) -> CommandResult:
    fence_input_vector(db, context.workspace_id, prepared, expected_capture=expected_capture)
    version = _new_version(db, context, artifact.id, spec, prepared, artifact.version_count + 1)
    materialization = insert_materialization(db, context, artifact.id, version, prepared)
    db.flush()
    artifact.head_version_id = version.id
    artifact.head_materialization_id = materialization.id
    artifact.version_count += 1
    artifact.title = spec.title
    artifact.record_revision += 1
    db.flush()
    _artifact_audit(
        db,
        context,
        AuditAction.UPDATE,
        artifact,
        {
            "version_id": str(version.id),
            "version_number": version.version_number,
            "materialization_id": str(materialization.id),
            "payload_hash": materialization.payload_hash,
        },
    )
    return CommandResult(
        status_code=200,
        result_kind="artifact",
        result_id=artifact.id,
        record_revision=artifact.record_revision,
        context_revision=None,
    )


def refresh_artifact(
    db: Session,
    context: CommandContext,
    artifact: Artifact,
    version: ArtifactVersion,
    prepared: PreparedArtifact,
) -> CommandResult:
    """Fence inputs and update the head materialization, reusing an identical existing row."""
    fence_input_vector(db, context.workspace_id, prepared)
    materialization = insert_materialization(db, context, artifact.id, version, prepared)
    db.flush()
    artifact.head_materialization_id = materialization.id
    artifact.record_revision += 1
    db.flush()
    _artifact_audit(
        db,
        context,
        AuditAction.UPDATE,
        artifact,
        {
            "version_id": str(version.id),
            "materialization_id": str(materialization.id),
            "payload_hash": materialization.payload_hash,
        },
    )
    return CommandResult(
        status_code=200,
        result_kind="artifact",
        result_id=artifact.id,
        record_revision=artifact.record_revision,
        context_revision=None,
    )


def archive_artifact(db: Session, context: CommandContext, artifact: Artifact) -> CommandResult:
    """Archive an artifact while preserving its versions and materializations.

    Raises:
        HTTPException: 409 (``artifact_already_archived``) if already archived.
    """
    if artifact.state == "archived":
        raise HTTPException(409, detail={"code": "artifact_already_archived"}, headers=NO_STORE)
    artifact.state = "archived"
    artifact.archived_at = utc_now()
    artifact.record_revision += 1
    db.flush()
    _artifact_audit(db, context, AuditAction.UPDATE, artifact, {"state": "archived"})
    return CommandResult(
        status_code=200,
        result_kind="artifact",
        result_id=artifact.id,
        record_revision=artifact.record_revision,
        context_revision=None,
    )
