"""Read the analysis choices of the scalar values a saved artifact displays."""

from collections import Counter
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_bytes
from app.models.domain import ArtifactDependency, ArtifactEdgeKind, ScientificInputManifest
from app.schemas.analysis_choice_records import CHOICE_RECORDS, ChoiceRecord
from app.schemas.artifact_choices import (
    ArtifactChoiceCount,
    ArtifactChoiceEvidence,
    ArtifactValueChoices,
)
from app.schemas.artifact_kpi import KpiPayload
from app.schemas.artifacts import ArtifactPayload, ResponseTablePayload


def _displayed_results(payload: ResponseTablePayload | KpiPayload) -> list[UUID]:
    if isinstance(payload, KpiPayload):
        return [contributor.analysis_result_id for contributor in payload.contributors]
    return [
        cell.analysis_result_id
        for row in payload.matrix.rows
        for cell in row.cells
        if cell.analysis_result_id is not None
        and cell.scalar is not None
        and (cell.scalar.value is not None or cell.scalar.outcome == "bounded")
    ]


def read_artifact_choices(
    db: Session,
    workspace_id: UUID,
    payload: ArtifactPayload | None,
    edges: Sequence[ArtifactDependency],
) -> ArtifactChoiceEvidence | None:
    """Summarize the pinned manifests for displayed values, including legacy values."""
    if not isinstance(payload, ResponseTablePayload | KpiPayload):
        return None
    displayed = _displayed_results(payload)
    displayed_ids = set(displayed)
    pins = {
        edge.analysis_result_id: edge.scientific_input_manifest_id
        for edge in edges
        if edge.edge_kind == ArtifactEdgeKind.RESPONSE_RESULT
        and edge.analysis_result_id in displayed_ids
        and edge.scientific_input_manifest_id is not None
    }
    manifest = ScientificInputManifest
    records_by_manifest = {}
    if pins:
        rows = db.execute(
            select(manifest.id, manifest.context["choices"].astext).where(
                manifest.workspace_id == workspace_id, manifest.id.in_(pins.values())
            )
        ).tuples()
        records_by_manifest = {
            manifest_id: CHOICE_RECORDS.validate_json(choices)
            for manifest_id, choices in rows
            if choices is not None
        }

    records: list[ChoiceRecord] = []
    indices: dict[bytes, int] = {}
    counts: Counter[int] = Counter()
    values: dict[UUID, ArtifactValueChoices] = {}
    unrecorded = 0
    for result_id in displayed:
        choices = records_by_manifest.get(pins.get(result_id))
        if choices is None:
            unrecorded += 1
            continue
        seen = set()
        marker_indices = []
        marker_keys = []
        for record in choices:
            identity = canonical_bytes(
                record.model_dump(mode="json", exclude={"non_default"}), ARTIFACT_V1
            )
            index = indices.setdefault(identity, len(records))
            if index == len(records):
                records.append(record)
            seen.add(index)
            if record.non_default:
                marker_indices.append(index)
                marker_keys.append(record.key)
        counts.update(seen)
        if marker_keys:
            values[result_id] = ArtifactValueChoices(
                non_default_choices=list(dict.fromkeys(marker_keys)),
                record_indices=list(dict.fromkeys(marker_indices)),
            )
    return ArtifactChoiceEvidence(
        choices=[
            ArtifactChoiceCount(record=record, value_count=counts[index])
            for index, record in enumerate(records)
        ],
        values=values,
        choices_not_recorded=unrecorded,
    )
