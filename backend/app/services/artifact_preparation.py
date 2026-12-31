"""Detached artifact evidence and the canonical identities used to publish it."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, NotRequired, TypedDict

from app.core.artifact_vocabulary import ArtifactKindName
from app.core.digests import ARTIFACT_V1, canonical_bytes, canonical_object, input_vector_digest
from app.schemas.artifacts import PAYLOAD_SCHEMA_BUILD, RENDERER_PROFILE
from app.schemas.scientific_queries import PAYLOAD_BYTES
from app.schemas.study_effects import StudyEffectsRead
from app.services.artifact_errors import ArtifactPreparationError
from app.services.artifact_response_evidence import ArtifactManifestFields, FrozenCell


class ArtifactEvidenceExtras(TypedDict):
    """Evidence fields supplied separately from the payload and manifest."""

    warnings: list[dict[str, object]]
    cells: NotRequired[list[FrozenCell]]
    effects: NotRequired[StudyEffectsRead]
    reviewed_catalog: NotRequired[str]


type ArtifactEvidence = tuple[
    dict[str, Any], list[dict[str, Any]], ArtifactManifestFields, ArtifactEvidenceExtras
]


@dataclass(frozen=True)
class PreparedArtifact:
    """Detached artifact evidence ready to fence and publish.

    ``reviewed_catalog`` is the whole catalog the reader reviewed a comparison with, when the
    evidence may only be saved while that catalog is current.
    """

    kind: ArtifactKindName
    payload: dict[str, Any]
    payload_bytes: int
    warnings: list[dict[str, object]]
    manifest_kind: str
    selection: dict[str, Any]
    catalog_fingerprint: str | None
    catalogue_epoch: int | None
    discovered_series_count: int | None
    original_point_count: int | None
    retained_point_count: int | None
    reduction_algorithm: str | None
    reduction_version: int | None
    edges: tuple[dict[str, Any], ...]
    definition_hash: str
    presentation_hash: str
    input_vector_hash: str
    payload_hash: str
    captured_at: datetime
    cells: tuple[FrozenCell, ...] = ()
    effects: StudyEffectsRead | None = None
    reviewed_catalog: str | None = None

    @property
    def renderer_profile(self) -> str:
        """Name the profile this payload was captured for."""
        return RENDERER_PROFILE

    @property
    def renderer_build(self) -> str:
        """Name the payload schema build that produced these bytes."""
        return PAYLOAD_SCHEMA_BUILD


def input_vector_hash(edges: tuple[dict[str, object], ...], selection: dict[str, Any]) -> str:
    """Hash ordered edge identities, cells that had no result and archived Effects runs."""
    identities = [
        {key: value for key, value in sorted(edge.items()) if value is not None} for edge in edges
    ]
    archived = selection.get("archived_run_ids")
    return input_vector_digest(
        identities
        + selection.get("uncomputed_cells", [])
        + ([{"archived_run_ids": archived}] if archived is not None else [])
    )


def checked_payload(payload: dict[str, object]) -> tuple[dict[str, Any], int]:
    """Canonicalize the evidence and enforce the shared payload ceiling."""
    frozen = canonical_object(payload, ARTIFACT_V1)
    size = len(canonical_bytes(frozen, ARTIFACT_V1))
    if size > PAYLOAD_BYTES:
        raise ArtifactPreparationError(
            "artifact_payload_too_large",
            status=413,
            payload_bytes=size,
            max_payload_bytes=PAYLOAD_BYTES,
        )
    return frozen, size
