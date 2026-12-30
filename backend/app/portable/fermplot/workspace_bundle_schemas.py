"""JSON Schemas embedded in each readable Workspace Bundle version."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from .workspace_bundle_models import (
    ArtifactBundleRecord,
    BoardBundleRecord,
    ExperimentBundleRecord,
    ExperimentEffectsCapturesRecord,
    ReportBundleRecord,
    RunDeclarationsRecord,
    RunRetainedResultsRecord,
    WorkspaceBundleManifest,
    WorkspaceBundleManifestBase,
    WorkspaceMeta,
)


# Every v1 archive embeds this model's schema, so its title and docstring are frozen too.
class WorkspaceBundleManifestV1(WorkspaceBundleManifestBase, frozen=True):
    """Root manifest covering every other member of a Workspace Bundle v1 ZIP."""

    model_config = ConfigDict(title="WorkspaceBundleManifest")

    bundle_format_version: Literal[1] = 1
    run_bundle_format_version: Literal[4] = 4


WORKSPACE_BUNDLE_SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "schemas/workspace.schema.json": WorkspaceMeta,
    "schemas/experiment.schema.json": ExperimentBundleRecord,
    "schemas/experiment-effects-captures.schema.json": ExperimentEffectsCapturesRecord,
    "schemas/run-declarations.schema.json": RunDeclarationsRecord,
    "schemas/run-retained-results.schema.json": RunRetainedResultsRecord,
    "schemas/report.schema.json": ReportBundleRecord,
    "schemas/artifact.schema.json": ArtifactBundleRecord,
    "schemas/board.schema.json": BoardBundleRecord,
}


def bundle_json_schemas(
    manifest_model: type[WorkspaceBundleManifestBase] = WorkspaceBundleManifest,
) -> dict[str, dict[str, Any]]:
    """Generate JSON Schema documents dynamically from the portable Pydantic models."""
    models = {"schemas/manifest.schema.json": manifest_model, **WORKSPACE_BUNDLE_SCHEMA_MODELS}
    return {member: model.model_json_schema() for member, model in models.items()}
