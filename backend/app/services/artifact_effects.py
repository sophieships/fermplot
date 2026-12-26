"""Load, render and retain an Effects artifact."""

from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.digests import payload_digest
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import ArtifactEdgeKind, Experiment
from app.models.effects_captures import ExperimentEffectsCapture
from app.schemas.auth import Principal
from app.schemas.effects_artifacts import EffectsPreviewPayload, EffectsSpec
from app.schemas.prepared_study import PreparedSelection
from app.schemas.study_effects import EffectsFit, ResponseEffects
from app.services.artifact_preparation import (
    ArtifactEvidence,
    PreparedArtifact,
    checked_payload,
    input_vector_hash,
)
from app.services.artifact_response_evidence import frozen_cells, prepared_manifest, response_edges
from app.services.effects.fit import searched_limit_ids
from app.services.effects.retained import (
    EffectsInputs,
    capture_effects,
    confirmed_runs,
    fit_effects,
    load_effects_inputs,
)


@dataclass(frozen=True)
class LoadedEffectsArtifact:
    """The detached inputs for rendering one Effects artifact."""

    spec: EffectsSpec
    selection: PreparedSelection
    inputs: EffectsInputs

    def factor_version_ids(self, response: ResponseEffects) -> dict[str, UUID]:
        """Match fit names to unambiguous planned versions consumed by the fitted units."""
        if not isinstance(response.fit, EffectsFit):
            return {}
        runs = {run_id for unit in response.fit.units for run_id in unit.run_ids}
        versions: dict[UUID, set[UUID]] = {}
        for row in self.inputs.study.rows:
            if row.id not in runs or row.unit is None:
                continue
            for item in row.unit.conditions:
                if item.kind == "planned":
                    versions.setdefault(item.factor_id, set()).add(item.factor_version_id)
        return {
            factor.name: next(iter(ids))
            for factor in self.inputs.factors
            if len(ids := versions.get(factor.id, set())) == 1
        }


def load_effects_artifact(
    db: Session, actor: Principal, spec: EffectsSpec
) -> LoadedEffectsArtifact:
    """Load the selected outcome and its evidence from the caller's snapshot."""
    selection = PreparedSelection(response_ids=[spec.response_id])
    inputs = load_effects_inputs(db, active_workspace(actor).id, spec.experiment_id, selection)
    return LoadedEffectsArtifact(spec, selection, inputs)


def render_effects_artifact(loaded: LoadedEffectsArtifact) -> ArtifactEvidence:
    """Fit the detached inputs and assemble the evidence after the snapshot closes."""
    fitted = fit_effects(loaded.inputs)
    effects, study = fitted.effects, loaded.inputs.study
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
    limited = searched_limit_ids(response)
    runs = {
        **dict.fromkeys(limited, fitted.fitted_runs),
        response.response_id: fitted.fitted_runs | confirmed_runs(response),
    }
    pinned = [
        (row, cell)
        for row in study.rows
        for cell in row.cells
        if row.id in runs.get(cell.response_id, ())
    ]
    cells = frozen_cells(pinned)
    edges = [
        {
            "edge_kind": ArtifactEdgeKind.EFFECTS_CAPTURE.value,
            "experiment_id": study.experiment_id,
            "response_id": loaded.spec.response_id,
        },
        {
            "edge_kind": ArtifactEdgeKind.EXPERIMENT.value,
            "experiment_id": study.experiment_id,
            "context_revision": int(study.context_revision),
        },
        *response_edges(study.experiment_id, pinned),
    ]
    manifest = prepared_manifest(
        study if limited else study.model_copy(update={"selection": loaded.selection}),
        cells,
    )
    manifest["selection"]["effects_factor_version_ids"] = {
        name: str(key) for name, key in loaded.factor_version_ids(response).items()
    }
    manifest["selection"]["archived_run_ids"] = sorted(
        str(row.id) for row in study.rows if row.archived
    )
    return (
        payload.model_dump(mode="json"),
        edges,
        manifest,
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
    frozen, size = checked_payload(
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
        input_vector_hash=input_vector_hash(edges, prepared.selection),
    )
