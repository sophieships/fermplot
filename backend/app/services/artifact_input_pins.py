"""Frozen artifact dependency identities and manifest selections."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import ArtifactDependency, ArtifactInputManifest, ArtifactManifestKind

type Cell = tuple[UUID, UUID]
type ConditionKeys = dict[str, str | None]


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
    condition_pin: tuple[str, str | None] | None = None


type Edges = Sequence[ArtifactDependency | FrozenEdge]


def frozen_edge(edge: dict, conditions: ConditionKeys) -> FrozenEdge:
    """Return the comparable identity of one prepared edge."""
    run = str(edge.get("run_id"))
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


def read_manifest_pins(
    db: Session, workspace_id: UUID, ids: Collection[UUID]
) -> tuple[dict[UUID, tuple[Cell, ...]], dict[UUID, ConditionKeys]]:
    """Read empty response cells and plotted run condition keys in one batch."""
    if not ids:
        return {}, {}
    manifest = ArtifactInputManifest
    rows = db.execute(
        select(
            manifest.id,
            manifest.manifest_kind,
            manifest.selection["uncomputed_cells"],
            manifest.selection["run_condition_keys"],
        ).where(manifest.id.in_(ids), manifest.workspace_id == workspace_id)
    ).tuples()
    uncomputed, conditions = {}, {}
    for manifest_id, kind, cells, keys in rows:
        if cells:
            uncomputed[manifest_id] = tuple(
                (UUID(group["response_id"]), UUID(run_id))
                for group in cells
                for run_id in group["run_ids"]
            )
        if kind == ArtifactManifestKind.SERIES_SELECTION and keys is not None:
            conditions[manifest_id] = keys
    return uncomputed, conditions
