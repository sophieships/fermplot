"""Artifact reads, three-axis freshness and the commands that publish saved evidence.

Preparation happens under its own short scientific snapshot, outside every publication
lock. The command transaction re-reads the frozen input vector under row locks taken in
canonical identity order, refuses a changed vector with ``inputs_changed``, and only
then inserts the immutable manifest, edges and materialization and advances the heads.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace, workspace_not_found
from app.core.clock import utc_now
from app.core.digests import ARTIFACT_V1, CanonicalizationError, canonical_bytes, dedup_key
from app.core.listing import after_cursor, encode_cursor, keyset_page, search_keyset
from app.core.run_status import ARCHIVED_RUN_STATUS
from app.db.database import engine, scientific_read_session
from app.kernel.refusals import Refusal, RefusalKind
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
    ArtifactDependencyRead,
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
    DataState,
    DataStateReason,
    RenderState,
)
from app.schemas.auth import Principal
from app.schemas.scientific_queries import CompareCapture
from app.services.artifact_errors import CompareCaptureChanged
from app.services.artifact_kinds import PreparedArtifact, definition_scope, prepare_artifact
from app.services.attribution import artifact_attribution
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.experiment_responses import latest_spec_versions
from app.services.initiating_authority import initiating_authority_fields
from app.services.pilot_catalogue_plans import active_plan
from app.services.response_dependencies import (
    CurrentCellInputs,
    PublishedResult,
    published_results,
    stale_reasons,
)
from app.services.scientific_catalog import locked_catalog_epoch, read_catalog_epoch

# A freshness filter is computed, not indexed, so one request examines a bounded
# number of artifacts and hands back a cursor rather than scanning the workspace.
FRESHNESS_SCAN_LIMIT = 500
FRESHNESS_WINDOW = 100


class InputsChanged(Refusal):
    """The frozen input vector no longer matches the current one; nothing was published."""

    def __init__(self) -> None:
        super().__init__(RefusalKind.BUSY, "inputs_changed", headers={"Retry-After": "1"})


def visible_artifact(
    db: Session, workspace_id: UUID, artifact_id: UUID, *, lock: bool = False
) -> Artifact:
    """Return one artifact this workspace owns, or a generic not-found.

    ``lock`` takes the row exclusively and overwrites whatever the session already holds,
    which a command needs before it reads the revision its ``If-Match`` is asserted
    against: two commands carrying the same precondition would otherwise both see the
    revision the route read before the lock, both pass, and the loser would advance the
    revision to a value the identity guard refuses.

    Raises:
        HTTPException: The artifact is hidden, foreign or absent (404).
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
class FrozenEdge:
    """One prepared edge's comparable identity, before any manifest owns it.

    Preparation happens outside the command transaction, so the fence needs the frozen
    identities without adding transient ``ArtifactDependency`` instances to the live
    session that is about to publish.
    """

    edge_kind: str
    manifest_id: UUID | None = None
    run_id: UUID | None = None
    experiment_id: UUID | None = None
    response_id: UUID | None = None
    analysis_result_id: UUID | None = None
    materialization_id: UUID | None = None
    data_revision: int | None = None
    context_revision: int | None = None
    catalogue_epoch: int | None = None


def frozen_edge(edge: dict) -> FrozenEdge:
    """Return the comparable identity of one prepared edge."""
    return FrozenEdge(
        edge_kind=edge["edge_kind"],
        run_id=edge.get("run_id"),
        experiment_id=edge.get("experiment_id"),
        response_id=edge.get("response_id"),
        analysis_result_id=edge.get("analysis_result_id"),
        materialization_id=edge.get("materialization_id"),
        data_revision=edge.get("data_revision"),
        context_revision=edge.get("context_revision"),
        catalogue_epoch=edge.get("catalogue_epoch"),
    )


@dataclass(frozen=True)
class ActiveSpec:
    """The newest spec version of one response."""

    id: UUID
    version: int
    method: str


Cell = tuple[UUID, UUID]


@dataclass(frozen=True)
class InputVector:
    """Current bounded identity of everything one materialization consumed.

    ``results`` and ``uncomputed`` are keyed by response and run: the result each pinned
    cell's pointer names now, and, per stored manifest, the cells that had none.
    """

    run_revisions: dict[UUID, int]
    archived_runs: frozenset[UUID]
    experiment_revisions: dict[UUID, int]
    archived_experiments: frozenset[UUID]
    active_specs: dict[UUID, ActiveSpec]
    retired_responses: frozenset[UUID]
    archived_citations: frozenset[UUID]
    catalogue_epoch: int
    plan: tuple[UUID, str] | None
    results: dict[Cell, PublishedResult]
    uncomputed: dict[UUID, tuple[Cell, ...]]


Edges = Sequence[ArtifactDependency | FrozenEdge]


def _pinned(edges: Edges, attribute: str, also: Sequence[UUID] = ()) -> list[UUID]:
    pinned = {getattr(edge, attribute) for edge in edges if getattr(edge, attribute)}
    return sorted(pinned.union(also), key=str)


def _uncomputed_cells(
    db: Session, workspace_id: UUID, edges: Edges
) -> dict[UUID, tuple[Cell, ...]]:
    """Read the cells each stored prepared-study manifest recorded as having no result."""
    manifests = {
        edge.manifest_id
        for edge in edges
        if edge.edge_kind == ArtifactEdgeKind.EXPERIMENT and edge.manifest_id is not None
    }
    if not manifests:
        return {}
    rows = db.execute(
        select(ArtifactInputManifest.id, ArtifactInputManifest.selection["uncomputed_cells"]).where(
            ArtifactInputManifest.id.in_(manifests),
            ArtifactInputManifest.workspace_id == workspace_id,
        )
    ).all()
    return {
        manifest_id: tuple(
            (UUID(group["response_id"]), UUID(run_id))
            for group in groups
            for run_id in group["run_ids"]
        )
        for manifest_id, groups in rows
        if groups
    }


def read_input_vector(
    db: Session, workspace_id: UUID, edges: Edges, *, lock: bool = False
) -> InputVector:
    """Read the current identity of every pinned input with bounded indexed lookups.

    Nothing here scans an observation table: runs, studies, response definitions, cited
    evidence and the catalogue epoch each answer from their own key. ``lock`` share-locks
    every identity the comparison then reads, in the order every other command already
    takes them — studies, then runs, then each pinned response with its newest spec
    version, and the catalogue epoch last, which is the order ``fence_catalog_epoch``
    requires. Taking a study before a run is what keeps an artifact command from
    deadlocking against ``edit_reference`` and ``admit_recompute``, which both hold the
    study exclusively while they wait for the run.

    Cited materializations are immutable and are read without a lock: archiving the
    artifact that owns one changes no byte of the evidence a citation pins. The active
    plan and the result pointers of the pinned cells are read without a lock too; one
    that moves after this read shows on the next freshness read.
    """
    uncomputed = _uncomputed_cells(db, workspace_id, edges)
    empty = [cell for cells in uncomputed.values() for cell in cells]
    runs = _pinned(edges, "run_id", [run_id for _, run_id in empty])
    experiments = _pinned(edges, "experiment_id")
    responses = _pinned(edges, "response_id", [response_id for response_id, _ in empty])
    citations = _pinned(edges, "materialization_id")
    run_statement = (
        select(Run.id, Run.data_revision, Run.status)
        .where(Run.id.in_(runs), Run.workspace_id == workspace_id)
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
    run_rows = db.execute(run_statement).all() if runs else []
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
        admitting = active_plan(db)
        if admitting is not None:
            plan = (admitting.registration.id, admitting.registration.plan_digest)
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
    return InputVector(
        run_revisions={row[0]: int(row[1]) for row in run_rows},
        archived_runs=frozenset(row[0] for row in run_rows if row[2] == ARCHIVED_RUN_STATUS),
        experiment_revisions={row[0]: int(row[1]) for row in experiment_rows},
        archived_experiments=frozenset(row[0] for row in experiment_rows if row[2] == "archived"),
        active_specs=active,
        retired_responses=frozenset(retired),
        archived_citations=frozenset(archived_citations),
        catalogue_epoch=locked_catalog_epoch(db) if lock else read_catalog_epoch(db),
        plan=plan,
        results=results,
        uncomputed=uncomputed,
    )


def cell_reasons(
    current: InputVector, response_id: UUID, run_id: UUID, analysis_result_id: UUID | None
) -> set[DataStateReason]:
    """Judge one pinned response cell, computed or empty, as the study matrix would now.

    A cell whose pointer names another result than the pinned one, or any result where
    none was pinned, is ``result_changed``. Otherwise the pinned result is the published
    one and is stale for exactly the reasons the matrix reports.
    """
    if response_id in current.retired_responses:
        return {"source_removed"}
    published = current.results.get((response_id, run_id))
    if (published.analysis_result_id if published else None) != analysis_result_id:
        return {"result_changed"}
    if published is None:
        return set()
    active = current.active_specs.get(response_id)
    plan_id, plan_digest = current.plan or (None, None)
    return set(
        stale_reasons(
            published.consumed,
            CurrentCellInputs(
                spec_version_id=active.id if active else None,
                spec_version=active.version if active else None,
                method=active.method if active else None,
                run_data_revision=current.run_revisions.get(run_id),
                catalogue_epoch=current.catalogue_epoch,
                plan_registration_id=plan_id,
                plan_digest=plan_digest,
            ),
        )
    )


def compare_input_vector(
    edges: Edges, current: InputVector
) -> tuple[DataState, list[DataStateReason]]:
    """Report data freshness by comparing frozen edges with current inputs."""
    reasons: set[DataStateReason] = set()
    unavailable = False
    for edge in edges:
        if edge.edge_kind == "run":
            if edge.run_id in current.archived_runs:
                unavailable = True
                reasons.add("run_archived")
            elif current.run_revisions.get(edge.run_id) != edge.data_revision:
                reasons.add("run_changed")
            if edge.catalogue_epoch != current.catalogue_epoch:
                reasons.add("catalogue_changed")
        elif edge.edge_kind == "experiment":
            if edge.experiment_id in current.archived_experiments:
                unavailable = True
                reasons.add("experiment_archived")
            elif current.experiment_revisions.get(edge.experiment_id) != edge.context_revision:
                reasons.add("context_changed")
            if edge.catalogue_epoch != current.catalogue_epoch:
                reasons.add("catalogue_changed")
        elif (
            edge.edge_kind == "response_result"
            and edge.response_id is not None
            and edge.run_id is not None
        ):
            reasons |= cell_reasons(current, edge.response_id, edge.run_id, edge.analysis_result_id)
        elif edge.edge_kind == "materialization" and edge.materialization_id in (
            current.archived_citations
        ):
            unavailable = True
            reasons.add("citation_removed")
    for manifest_id in {edge.manifest_id for edge in edges}:
        for response_id, run_id in current.uncomputed.get(manifest_id, ()):
            reasons |= cell_reasons(current, response_id, run_id, None)
    if unavailable or "source_removed" in reasons:
        return "unavailable", sorted(reasons)
    return ("stale" if reasons else "fresh"), sorted(reasons)


_PAYLOADS = TypeAdapter(ArtifactPayload)


def payload_is_supported(materialization: ArtifactMaterialization) -> bool:
    """Validate a stored payload on read; an unsupported one stays retained and explicit.

    Validation runs over the canonical bytes rather than the decoded object, because the
    closed payload schemas are strict and a stored UUID or timestamp is a JSON string.
    """
    if (
        materialization.renderer_profile not in SUPPORTED_RENDERER_PROFILES
        or materialization.renderer_build not in SUPPORTED_PAYLOAD_BUILDS
    ):
        return False
    try:
        _PAYLOADS.validate_json(canonical_bytes(materialization.payload, ARTIFACT_V1))
    except (ValidationError, CanonicalizationError):
        return False
    return True


def _render_state(materialization: ArtifactMaterialization) -> RenderState:
    return "supported" if payload_is_supported(materialization) else "unsupported"


def read_edges(db: Session, manifest_id: UUID) -> list[ArtifactDependency]:
    """Read one manifest's ordered dependency edges."""
    return list(
        db.scalars(
            select(ArtifactDependency)
            .where(ArtifactDependency.manifest_id == manifest_id)
            .order_by(ArtifactDependency.ordinal)
        ).all()
    )


def freshness(
    db: Session,
    workspace_id: UUID,
    artifact: Artifact,
    materialization: ArtifactMaterialization,
) -> ArtifactFreshness:
    """Report the three independent freshness axes of one saved materialization."""
    edges = read_edges(db, materialization.input_manifest_id)
    data_state, reasons = compare_input_vector(edges, read_input_vector(db, workspace_id, edges))
    return ArtifactFreshness(
        data_state=data_state,
        definition_state=(
            "current" if materialization.version_id == artifact.head_version_id else "older_version"
        ),
        render_state=_render_state(materialization),
        reasons=reasons,
    )


def _artifact_read(
    artifact: Artifact,
    freshness_of: ArtifactFreshness | None,
    head_spec: dict | None,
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
        scope=None if head_spec is None else definition_scope(artifact.kind, head_spec),
    )


def _head_specs(db: Session, artifacts: Sequence[Artifact]) -> dict[UUID, dict]:
    """Read every listed artifact's head definition in one statement, keyed by artifact."""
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
    """Report many materializations' freshness in three reads, not three reads per row.

    Every named materialization's edges are loaded together and compared against one
    combined current input vector, so a hundred-item page or board costs the same
    bounded lookups a single artifact does. The result is keyed by materialization.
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
    """Report the freshness of a page of artifacts, keyed by artifact."""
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
        spec=version.spec,
        author=artifact_attribution(version),
        created_at=version.created_at,
    )


def _dependency_read(edge: ArtifactDependency) -> ArtifactDependencyRead:
    return ArtifactDependencyRead(
        edge_kind=edge.edge_kind,
        run_id=edge.run_id,
        acquisition_id=edge.acquisition_id,
        data_source_id=edge.data_source_id,
        source_sha256=edge.source_sha256,
        experiment_id=edge.experiment_id,
        response_id=edge.response_id,
        spec_version_id=edge.spec_version_id,
        analysis_run_id=edge.analysis_run_id,
        analysis_result_id=edge.analysis_result_id,
        scientific_input_manifest_id=edge.scientific_input_manifest_id,
        materialization_id=edge.materialization_id,
        data_revision=edge.data_revision,
        context_revision=edge.context_revision,
        catalogue_epoch=edge.catalogue_epoch,
        digest=edge.digest,
    )


def _materialization_read(
    db: Session, workspace_id: UUID, artifact: Artifact, row: ArtifactMaterialization
) -> ArtifactMaterializationRead:
    manifest = db.get_one(ArtifactInputManifest, row.input_manifest_id)
    edges = read_edges(db, row.input_manifest_id)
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
            dependencies=[_dependency_read(edge) for edge in edges],
        ),
        freshness=freshness(db, workspace_id, artifact, row),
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
    """List this workspace's artifacts newest first, behind a stable scoped cursor.

    State, kind, and title filters narrow the statement itself. Freshness
    is computed rather than stored, so ``data_state`` narrows scanned windows instead: at
    most ``FRESHNESS_SCAN_LIMIT`` artifacts are examined per request and the cursor names
    the last artifact examined, which is the last returned only when the page filled. The
    cursor's scope carries every filter, so a cursor minted under one selection is refused
    under another.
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
    statement: Select[tuple[Artifact]],
    *,
    limit: int,
    data_state: str,
) -> tuple[list[Artifact], dict[UUID, ArtifactFreshness], Artifact | None]:
    """Scan bounded windows for artifacts whose head evidence reports ``data_state``."""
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
    """Read one artifact with its head definition and head evidence resolved."""
    workspace_id = active_workspace(actor).id
    artifact = visible_artifact(db, workspace_id, artifact_id)
    version = (
        db.get(ArtifactVersion, artifact.head_version_id) if artifact.head_version_id else None
    )
    materialization = (
        db.get(ArtifactMaterialization, artifact.head_materialization_id)
        if artifact.head_materialization_id
        else None
    )
    return ArtifactDetail(
        artifact=_artifact_read(
            artifact,
            None
            if materialization is None
            else freshness(db, workspace_id, artifact, materialization),
            None if version is None else version.spec,
        ),
        head_version=None if version is None else _version_read(version),
        head_materialization=(
            None
            if materialization is None
            else _materialization_read(db, workspace_id, artifact, materialization)
        ),
    )


def read_versions(
    db: Session, actor: Principal, artifact_id: UUID, *, limit: int, cursor: str | None
) -> ArtifactVersionPage:
    """List one artifact's definitions newest first, behind a stable scoped cursor."""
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
    """Read one saved materialization after checking its complete owning chain."""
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
    """Prepare one definition in its own short read-only snapshot, holding no lock.

    Raises:
        HTTPException: The snapshot was unavailable, or the kind refused the selection.
        ExperimentRefused: The prepared study refused the selection.
    """
    with scientific_read_session(engine) as snapshot:
        return prepare_artifact(snapshot, actor, spec, expected_capture=expected_capture)


def fence_prepared(db: Session, workspace_id: UUID, prepared: Sequence[PreparedArtifact]) -> None:
    """Refuse publication when any prepared input vector is no longer current.

    Every prepared definition is fenced under one pass of share locks, so a command
    publishing several artifacts together takes its locks once, in canonical identity
    order, and either publishes a mutually coherent set or publishes nothing.

    A cited materialization is exempt: it is an immutable row pinned by its payload
    digest, so archiving the artifact that owns it removes no evidence and cannot make
    this publication wrong. Readers still see that archival on the freshness axis as
    ``citation_removed``.

    A response cell is fenced on its judgement, not on being fresh: evidence may be
    published over a cell the matrix already shows as stale, and is then stale itself.
    What refuses is a cell whose result or whose reasons differ from the prepared ones.

    Raises:
        InputsChanged: A pinned run, study, response cell or the catalogue epoch moved
            between preparation and this transaction. Nothing is published.
    """
    cells = [cell for item in prepared for cell in item.cells]
    frozen = [
        frozen_edge(edge)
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
    current = read_input_vector(db, workspace_id, [*frozen, *pinned_cells], lock=True)
    _, reasons = compare_input_vector(frozen, current)
    if set(reasons) - {"citation_removed"} or any(
        cell_reasons(current, cell.response_id, cell.run_id, cell.analysis_result_id)
        != cell.reasons
        for cell in cells
    ):
        raise InputsChanged()


def fence_input_vector(db: Session, workspace_id: UUID, prepared: PreparedArtifact) -> None:
    """Refuse publication when the prepared input vector is no longer current."""
    fence_prepared(db, workspace_id, [prepared])


def insert_materialization(
    db: Session,
    context: CommandContext,
    artifact_id: UUID,
    version: ArtifactVersion,
    prepared: PreparedArtifact,
    identity: UUID | None = None,
) -> ArtifactMaterialization:
    """Reuse the semantically identical evidence of this version, or insert new evidence."""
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
    # The manifest must exist before its edges: the dependency insert is a composite
    # foreign key, and unit-of-work table ordering does not order these two on its own.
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
    """Insert and audit a new artifact, returning it and its first materialization ID.

    The heads are set on the artifact row itself: both pointers are deferrable, so the
    identity, its definition and its evidence are all published or none of them are. The
    caller has already fenced the prepared input vector inside this transaction.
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
    pinned_compare: bool = False,
) -> CommandResult:
    """Fence the prepared inputs, then publish one new artifact and its first evidence."""
    try:
        fence_input_vector(db, context.workspace_id, prepared)
    except InputsChanged as exc:
        if not pinned_compare:
            raise
        raise CompareCaptureChanged() from exc
    artifact, _ = insert_artifact(db, context, spec, prepared)
    return CommandResult(
        status_code=201,
        result_kind="artifact",
        result_id=artifact.id,
        record_revision=artifact.record_revision,
        context_revision=None,
    )


def _artifact_audit(
    db: Session, context: CommandContext, action: AuditAction, artifact: Artifact, after: dict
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
) -> CommandResult:
    """Publish a new definition and its evidence, leaving every earlier payload untouched."""
    fence_input_vector(db, context.workspace_id, prepared)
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
    """Re-materialize the head definition; a semantically identical result is reused."""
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
    """Archive the identity; every version, payload and pin is preserved exactly."""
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
