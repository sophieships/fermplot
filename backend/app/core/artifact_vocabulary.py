"""String vocabularies shared by artifact storage and response schemas."""

from typing import Literal

ArtifactKindName = Literal["timeseries:v1", "response_table:v1", "kpi:v1", "markdown:v1"]
ArtifactState = Literal["active", "archived"]
ArtifactEdgeKindName = Literal[
    "run", "acquisition", "data_source", "experiment", "response_result", "materialization"
]
ArtifactManifestKindName = Literal["series_selection:v1", "prepared_study:v1", "citations:v1"]
AttributionPrincipalType = Literal["user", "service"]
AttributionCredentialKind = Literal["session", "api_key", "development", "delegated"]
