"""Shared artifact kinds and byte ceilings for scientific payloads and artifact specs."""

from typing import Literal

ArtifactKindName = Literal["timeseries:v1", "response_table:v1", "kpi:v1", "markdown:v1"]

SCIENTIFIC_PAYLOAD_BYTES = 5 * 1024 * 1024
ARTIFACT_SPEC_BYTES = 256 * 1024
