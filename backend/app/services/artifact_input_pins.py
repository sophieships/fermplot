"""Frozen artifact dependency identities and manifest selections."""

from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Self
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.artifact_vocabulary import DataStateReason
from app.models.analysis_plans import (
    ExperimentAnalysisPlanFactorCoding,
    ExperimentAnalysisPlanRevision,
)
from app.models.domain import (
    ArtifactDependency,
    ArtifactInputManifest,
    ArtifactManifestKind,
    DesignRole,
    Experiment,
    ExperimentDesignUnit,
)
from app.models.effects_captures import ExperimentEffectsCapture
from app.schemas.artifacts import ArtifactDependencyRead
from app.services.comparison_collectors import COMPARISON_CALCULATION_VERSION
from app.services.effects.retained import effects_model_version

type Cell = tuple[UUID, UUID]
type ConditionKeys = dict[str, str | None]
type CatalogueUnits = dict[str, list[str]]
type CatalogueScope = tuple[str, tuple[str, ...]]


@dataclass(frozen=True)
class EffectsRevision:
    plan_revision: int
    model_version: int | None

    @classmethod
    def captured(cls, revision: int, version: int, digest: str | None) -> Self:
        # A design refusal without model inputs can reuse its first capture across builds.
        return cls(revision, version if digest is not None else None)


@dataclass(frozen=True)
class EffectsCohort:
    """The runs of a captured study and which of them were archived."""

    runs: frozenset[UUID]
    archived: frozenset[UUID]

    @classmethod
    def captured(cls, runs: Collection[str], archived: Collection[str]) -> Self:
        return cls(frozenset(map(UUID, runs)), frozenset(map(UUID, archived)))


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
    effects: EffectsRevision | None = None
    cohort: EffectsCohort | None = None
    data_revision: int | None = None
    context_revision: int | None = None
    catalogue_epoch: int | None = None
    catalogue_scopes: dict[str, str] | None = None
    catalogue_units: CatalogueUnits | None = None
    condition_pin: tuple[str, str | None] | None = None


type Edges = Sequence[ArtifactDependency | FrozenEdge]


def frozen_edge(
    edge: dict[str, Any], selection: dict[str, Any], payload: dict[str, Any]
) -> FrozenEdge:
    """Return the comparable identity of one prepared edge."""
    conditions = selection.get("run_condition_keys", {})
    run = str(edge.get("run_id"))
    capture = edge["edge_kind"] == "effects_capture"
    return FrozenEdge(
        edge_kind=edge["edge_kind"],
        run_id=edge.get("run_id"),
        experiment_id=edge.get("experiment_id"),
        response_id=edge.get("response_id"),
        analysis_result_id=edge.get("analysis_result_id"),
        materialization_id=edge.get("materialization_id"),
        capture_id=edge.get("capture_id"),
        effects=(
            EffectsRevision.captured(
                payload["analysis_plan_revision"],
                payload["model_version"],
                payload["inputs_digest"],
            )
            if capture
            else None
        ),
        cohort=(
            EffectsCohort.captured(selection["resolved_run_ids"], selection["archived_run_ids"])
            if capture
            else None
        ),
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


def effects_cohort(
    edge: ArtifactDependency | FrozenEdge, pins: dict[UUID, EffectsCohort]
) -> EffectsCohort:
    """Return the study runs behind an Effects capture edge."""
    if isinstance(edge, FrozenEdge):
        assert edge.cohort is not None
        return edge.cohort
    return pins[edge.manifest_id]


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


class ComparisonPins(NamedTuple):
    """What a treatment comparison read beyond its edges.

    ``unit_adoptions`` maps each metric with a channel that reported no unit to the canonical
    unit the active plan adopted for it, or to None when the plan withheld those readings.
    """

    calculation_version: int
    unit_adoptions: dict[str, str | None]

    def changes(self, adopted: dict[str, str]) -> set[DataStateReason]:
        reasons: set[DataStateReason] = set()
        if self.calculation_version != COMPARISON_CALCULATION_VERSION:
            reasons.add("method_changed")
        if any(adopted.get(metric) != unit for metric, unit in self.unit_adoptions.items()):
            reasons.add("plan_changed")
        return reasons


def read_manifest_pins(
    db: Session, workspace_id: UUID, edges: Edges
) -> tuple[
    dict[UUID, tuple[Cell, ...]],
    dict[UUID, ConditionKeys],
    dict[UUID, CatalogueUnits],
    dict[UUID, EffectsCohort],
    dict[UUID, ComparisonPins],
]:
    """Read empty cells, conditions, units, Effects cohorts and Compare pins in one batch."""
    ids = {edge.manifest_id for edge in edges if edge.manifest_id is not None}
    captures = {edge.manifest_id for edge in edges if edge.edge_kind == "effects_capture"}
    if not ids:
        return {}, {}, {}, {}, {}
    manifest = ArtifactInputManifest
    rows = db.execute(
        select(
            manifest.id,
            manifest.manifest_kind,
            manifest.selection["uncomputed_cells"],
            manifest.selection["run_condition_keys"],
            manifest.selection["catalogue_units"],
            manifest.selection["resolved_run_ids"],
            manifest.selection["archived_run_ids"],
            manifest.selection["calculation_version"],
            manifest.selection["unit_adoptions"],
        ).where(manifest.id.in_(ids), manifest.workspace_id == workspace_id)
    )
    uncomputed, conditions, units = {}, {}, {}
    cohorts, comparisons = {}, {}
    for manifest_id, kind, cells, keys, unit_ids, runs, archived, version, adoptions in rows:
        if manifest_id in captures:
            cohorts[manifest_id] = EffectsCohort.captured(runs, archived)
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
        if kind == ArtifactManifestKind.TREATMENT_COMPARISON:
            comparisons[manifest_id] = ComparisonPins(version, adoptions)
    return uncomputed, conditions, units, cohorts, comparisons


def effects_revisions(
    db: Session, workspace_id: UUID, edges: Edges
) -> tuple[dict[UUID, EffectsRevision], dict[UUID, EffectsRevision]]:
    """Read current and pinned Effects plan and model versions without refitting."""
    experiment_ids = {edge.experiment_id for edge in edges if edge.edge_kind == "effects_capture"}
    if not experiment_ids:
        return {}, {}
    plan = ExperimentAnalysisPlanRevision
    latest_id = (
        select(plan.id)
        .where(plan.workspace_id == workspace_id, plan.experiment_id == Experiment.id)
        .order_by(plan.revision.desc())
        .limit(1)
        .correlate(Experiment)
        .scalar_subquery()
    )
    unit = ExperimentDesignUnit
    # Match prepare_effects_design even when only one half of the declaration exists.
    strata = plan.factor_codings.any(ExperimentAnalysisPlanFactorCoding.stratum.is_not(None))
    labels = (
        select(unit.id)
        .where(
            unit.workspace_id == workspace_id,
            unit.experiment_id == Experiment.id,
            unit.retired_at.is_(None),
            unit.design_role != DesignRole.VALIDATION,
            unit.sample_role.in_(("treatment", "control")),
            unit.whole_plot_label.is_not(None),
        )
        .exists()
    )
    latest = db.execute(
        select(Experiment.id, plan.revision, strata | labels)
        .select_from(Experiment)
        .join(plan, plan.id == latest_id)
        .where(Experiment.workspace_id == workspace_id, Experiment.id.in_(experiment_ids))
    ).all()
    capture_ids = {edge.capture_id for edge in edges if edge.capture_id is not None}
    capture = ExperimentEffectsCapture
    pinned = (
        db.execute(
            select(capture.id, plan.revision, capture.model_version, capture.inputs_digest)
            .join(plan, capture.plan_revision_id == plan.id)
            .where(capture.workspace_id == workspace_id, capture.id.in_(capture_ids))
        ).all()
        if capture_ids
        else ()
    )
    return (
        {
            experiment: EffectsRevision(revision, effects_model_version(split_plot=split))
            for experiment, revision, split in latest
        },
        {
            identity: EffectsRevision.captured(revision, version, digest)
            for identity, revision, version, digest in pinned
        },
    )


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
