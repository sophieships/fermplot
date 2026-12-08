"""Frozen artifact dependency identities and manifest selections."""

from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.analysis_plans import ExperimentAnalysisPlanRevision
from app.models.domain import (
    ArtifactDependency,
    ArtifactInputManifest,
    ArtifactManifestKind,
    Experiment,
)
from app.models.effects_captures import ExperimentEffectsCapture
from app.schemas.artifacts import ArtifactDependencyRead

type Cell = tuple[UUID, UUID]
type ConditionKeys = dict[str, str | None]
type CatalogueUnits = dict[str, list[str]]
type CatalogueScope = tuple[str, tuple[str, ...]]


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
    capture_id: UUID | None = None
    analysis_plan_revision: int | None = None
    data_revision: int | None = None
    context_revision: int | None = None
    catalogue_epoch: int | None = None
    catalogue_scopes: dict[str, str] | None = None
    catalogue_units: CatalogueUnits | None = None
    condition_pin: tuple[str, str | None] | None = None


type Edges = Sequence[ArtifactDependency | FrozenEdge]


def frozen_edge(
    edge: dict[str, Any],
    selection: dict[str, Any],
    *,
    analysis_plan_revision: int | None = None,
) -> FrozenEdge:
    """Return the comparable identity of one prepared edge."""
    conditions = selection.get("run_condition_keys", {})
    run = str(edge.get("run_id"))
    return FrozenEdge(
        edge_kind=edge["edge_kind"],
        run_id=edge.get("run_id"),
        experiment_id=edge.get("experiment_id"),
        response_id=edge.get("response_id"),
        analysis_result_id=edge.get("analysis_result_id"),
        materialization_id=edge.get("materialization_id"),
        capture_id=edge.get("capture_id"),
        analysis_plan_revision=analysis_plan_revision,
        data_revision=edge.get("data_revision"),
        context_revision=edge.get("context_revision"),
        catalogue_epoch=edge.get("catalogue_epoch"),
        catalogue_scopes=edge.get("catalogue_scopes"),
        catalogue_units=selection.get("catalogue_units"),
        condition_pin=(run, conditions[run]) if run in conditions else None,
    )


def condition_pin(
    edge: ArtifactDependency | FrozenEdge, pins: dict[UUID, ConditionKeys]
) -> tuple[str, str | None] | None:
    """Return the plotted run and its pinned key when the capture records one."""
    if isinstance(edge, FrozenEdge):
        return edge.condition_pin
    keys = pins.get(edge.manifest_id, {})
    run = str(edge.run_id)
    return (run, keys[run]) if run in keys else None


def catalogue_scope_pins(
    edge: ArtifactDependency | FrozenEdge, units: dict[UUID, CatalogueUnits]
) -> Iterator[tuple[CatalogueScope, str]]:
    """Pair each pinned digest with the metric and frozen unit IDs it scopes."""
    if edge.edge_kind != "run":
        return
    scopes = edge.catalogue_scopes
    if scopes is None or not scopes:
        return
    seeds = edge.catalogue_units if isinstance(edge, FrozenEdge) else units.get(edge.manifest_id)
    for metric_id, digest in scopes.items():
        yield (metric_id, tuple((seeds or {}).get(metric_id, ()))), digest


def read_manifest_pins(
    db: Session, workspace_id: UUID, ids: Collection[UUID]
) -> tuple[dict[UUID, tuple[Cell, ...]], dict[UUID, ConditionKeys], dict[UUID, CatalogueUnits]]:
    """Read empty cells, plotted conditions and consumed unit IDs in one batch."""
    if not ids:
        return {}, {}, {}
    manifest = ArtifactInputManifest
    rows = db.execute(
        select(
            manifest.id,
            manifest.manifest_kind,
            manifest.selection["uncomputed_cells"],
            manifest.selection["run_condition_keys"],
            manifest.selection["catalogue_units"],
        ).where(manifest.id.in_(ids), manifest.workspace_id == workspace_id)
    ).tuples()
    uncomputed, conditions, units = {}, {}, {}
    for manifest_id, kind, cells, keys, unit_ids in rows:
        if cells:
            uncomputed[manifest_id] = tuple(
                (UUID(group["response_id"]), UUID(run_id))
                for group in cells
                for run_id in group["run_ids"]
            )
        if kind == ArtifactManifestKind.SERIES_SELECTION and keys is not None:
            conditions[manifest_id] = keys
        if unit_ids:
            units[manifest_id] = unit_ids
    return uncomputed, conditions, units


def effects_revisions(
    db: Session, workspace_id: UUID, edges: Edges
) -> tuple[dict[UUID, int], dict[UUID, int]]:
    """Read the current and captured plan revisions of pinned Effects outcomes."""
    experiment_ids = {edge.experiment_id for edge in edges if edge.edge_kind == "effects_capture"}
    if not experiment_ids:
        return {}, {}
    plan = ExperimentAnalysisPlanRevision
    revision = (
        select(plan.revision)
        .where(plan.workspace_id == workspace_id, plan.experiment_id == Experiment.id)
        .order_by(plan.revision.desc())
        .limit(1)
        .scalar_subquery()
    )
    latest = (
        db.execute(
            select(Experiment.id, revision).where(
                Experiment.workspace_id == workspace_id, Experiment.id.in_(experiment_ids)
            )
        )
        .tuples()
        .all()
    )
    capture_ids = {edge.capture_id for edge in edges if edge.capture_id is not None}
    capture = ExperimentEffectsCapture
    pinned = (
        db.execute(
            select(capture.id, plan.revision)
            .join(plan, capture.plan_revision_id == plan.id)
            .where(capture.workspace_id == workspace_id, capture.id.in_(capture_ids))
        )
        .tuples()
        .all()
        if capture_ids
        else ()
    )
    return dict(latest), dict(pinned)


def read_edges(db: Session, manifest_id: UUID) -> list[ArtifactDependency]:
    """Read one manifest's ordered dependency edges."""
    return list(
        db.scalars(
            select(ArtifactDependency)
            .where(ArtifactDependency.manifest_id == manifest_id)
            .order_by(ArtifactDependency.ordinal)
        ).all()
    )


def dependency_read(edge: ArtifactDependency) -> ArtifactDependencyRead:
    """Expose the scoped identities and digests of an immutable edge."""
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
        capture_id=edge.capture_id,
        data_revision=edge.data_revision,
        context_revision=edge.context_revision,
        catalogue_epoch=edge.catalogue_epoch,
        digest=edge.digest,
    )
