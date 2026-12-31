"""String vocabularies shared by artifact storage and response schemas."""

from typing import Literal

TITLE_MAX = 200

ArtifactKindName = Literal[
    "timeseries:v1",
    "response_table:v1",
    "kpi:v1",
    "markdown:v1",
    "effects:v1",
    "treatment_comparison:v1",
]
EffectsCaptureCause = Literal["completion", "plan_revision", "artifact"]
ArtifactState = Literal["active", "archived"]
ArtifactEdgeKindName = Literal[
    "run",
    "acquisition",
    "data_source",
    "experiment",
    "response_result",
    "materialization",
    "effects_capture",
]
ArtifactManifestKindName = Literal[
    "series_selection:v1", "prepared_study:v1", "citations:v1", "treatment_comparison:v1"
]
AttributionPrincipalType = Literal["user", "service"]
AttributionCredentialKind = Literal["session", "development", "delegated"]

DataState = Literal["fresh", "stale", "unavailable"]
DefinitionState = Literal["current", "older_version"]
RenderState = Literal["supported", "unsupported"]
DataStateReason = Literal[
    "run_changed",
    "catalogue_changed",
    "context_changed",
    "condition_changed",
    "spec_changed",
    "method_changed",
    "resolver_changed",
    "plan_changed",
    "analysis_plan_changed",
    "result_changed",
    "run_archived",
    "experiment_archived",
    "source_removed",
    "citation_removed",
]
