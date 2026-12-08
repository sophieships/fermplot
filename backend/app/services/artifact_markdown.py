"""Prepare a narrative artifact with citations pinned to materializations."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.digests import ARTIFACT_V1, canonical_bytes
from app.kernel.refusals import NotVisible
from app.models.domain import ArtifactEdgeKind, ArtifactManifestKind, ArtifactMaterialization
from app.schemas.artifacts import (
    NARRATIVE_BYTES,
    MarkdownPayload,
    MarkdownSpec,
    NarrativeBlock,
    NarrativeInline,
    ResolvedCitation,
)
from app.schemas.auth import Principal
from app.services.artifact_errors import ArtifactPreparationError
from app.services.artifact_preparation import ArtifactEvidence
from app.services.artifact_response_evidence import ArtifactManifestFields


def prepare_markdown(db: Session, actor: Principal, spec: MarkdownSpec) -> ArtifactEvidence:
    """Freeze every citation to the exact materialization the author wrote against."""
    narrative_bytes = len(
        canonical_bytes([block.model_dump(mode="json") for block in spec.blocks], ARTIFACT_V1)
    )
    if narrative_bytes > NARRATIVE_BYTES:
        raise ArtifactPreparationError("artifact_narrative_too_large", status=413)
    cited: list[UUID] = []
    labels: dict[UUID, str | None] = {}
    for block in spec.blocks:
        for node in inline_nodes(block):
            if node.type == "citation" and node.materialization_id not in labels:
                cited.append(node.materialization_id)
                labels[node.materialization_id] = node.label
    workspace_id = active_workspace(actor).id
    rows = (
        db.execute(
            select(ArtifactMaterialization)
            .where(
                ArtifactMaterialization.id.in_(cited),
                ArtifactMaterialization.workspace_id == workspace_id,
            )
            .order_by(ArtifactMaterialization.id)
        )
        .scalars()
        .all()
        if cited
        else []
    )
    found = {row.id: row for row in rows}
    if set(found) != set(cited):
        raise NotVisible()
    citations = [
        ResolvedCitation(
            materialization_id=identity,
            artifact_id=found[identity].artifact_id,
            version_id=found[identity].version_id,
            label=labels[identity],
            payload_hash=found[identity].payload_hash,
        )
        for identity in cited
    ]
    payload = MarkdownPayload(
        kind="markdown:v1",
        blocks=list(spec.blocks),
        citations=citations,
        narrative_bytes=narrative_bytes,
    )
    edges = [
        {
            "edge_kind": ArtifactEdgeKind.MATERIALIZATION.value,
            "materialization_id": citation.materialization_id,
            "digest": citation.payload_hash,
        }
        for citation in citations
    ]
    manifest: ArtifactManifestFields = {
        "manifest_kind": ArtifactManifestKind.CITATIONS.value,
        "selection": {
            "schema_version": 1,
            "cited_materialization_ids": [
                str(citation.materialization_id) for citation in citations
            ],
        },
        "catalog_fingerprint": None,
        "catalogue_epoch": None,
        "discovered_series_count": None,
        "original_point_count": None,
        "retained_point_count": None,
        "reduction_algorithm": None,
        "reduction_version": None,
    }
    return payload.model_dump(mode="json"), edges, manifest, {"warnings": []}


def inline_nodes(block: NarrativeBlock) -> list[NarrativeInline]:
    """Return the inline content of a narrative block in reading order."""
    if block.type == "list":
        return [node for item in block.items for node in item]
    return list(block.content)
