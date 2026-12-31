"""Catalogue and listing scope of supported artifact kinds."""

from typing import TypedDict

from app.core.artifact_vocabulary import ArtifactKindName
from app.models.domain import ArtifactKind
from app.schemas.artifact_kpi import KpiPayload
from app.schemas.artifacts import (
    PAYLOAD_SCHEMA_BUILD,
    RENDERER_PROFILE,
    ArtifactScope,
    KpiSpec,
    MarkdownPayload,
    MarkdownSpec,
    ResponseTablePayload,
    ResponseTableSpec,
    SeriesPayload,
    TimeseriesSpec,
    read_artifact_spec,
)
from app.schemas.effects_artifacts import EffectsPayload, EffectsSpec
from app.schemas.treatment_comparison_artifacts import TreatmentComparisonPayload
from app.schemas.treatment_comparison_specs import TreatmentComparisonSpec
from app.services.artifact_markdown import inline_nodes

# The one place a kind's name, its two schemas and its preparation mode are declared.
KIND_REGISTRY = (
    ("timeseries:v1", TimeseriesSpec, SeriesPayload, "Time series", True),
    ("response_table:v1", ResponseTableSpec, ResponseTablePayload, "Response table", True),
    ("kpi:v1", KpiSpec, KpiPayload, "Key performance indicator", True),
    ("markdown:v1", MarkdownSpec, MarkdownPayload, "Narrative", False),
    (ArtifactKind.EFFECTS.value, EffectsSpec, EffectsPayload, "Effects", False),
    (
        ArtifactKind.TREATMENT_COMPARISON.value,
        TreatmentComparisonSpec,
        TreatmentComparisonPayload,
        "Treatment comparison",
        False,
    ),
)


def supports_async_preparation(kind: str) -> bool:
    """Report whether this kind's evidence may be prepared in a durable request."""
    return next(entry[4] for entry in KIND_REGISTRY if entry[0] == kind)


def definition_scope(spec: dict[str, object]) -> ArtifactScope:
    """Count what one stored definition names, for a listing to say what it covers."""
    definition = read_artifact_spec(spec)
    if isinstance(definition, MarkdownSpec):
        cited = {
            node.materialization_id
            for block in definition.blocks
            for node in inline_nodes(block)
            if node.type == "citation"
        }
        return ArtifactScope(
            run_count=None,
            metric_count=None,
            response_count=None,
            citation_count=len(cited) or None,
        )
    if isinstance(definition, TimeseriesSpec):
        metrics = definition.query.metric_ids
        return ArtifactScope(
            run_count=len(definition.query.run_ids),
            metric_count=(len(metrics) or None) if metrics is not None else None,
            response_count=None,
            citation_count=None,
        )
    if isinstance(definition, TreatmentComparisonSpec):
        request = definition.request
        return ArtifactScope(
            run_count=len(request.run_ids),
            metric_count=len(request.metrics) if request.metrics is not None else None,
            response_count=None,
            citation_count=None,
        )
    if isinstance(definition, EffectsSpec):
        return ArtifactScope(
            run_count=None, metric_count=None, response_count=1, citation_count=None
        )
    runs = definition.query.run_ids
    responses = (
        [definition.response_id]
        if isinstance(definition, KpiSpec)
        else definition.query.response_ids
    )
    return ArtifactScope(
        run_count=len(runs) if runs is not None else None,
        metric_count=None,
        response_count=len(responses) if responses is not None else None,
        citation_count=None,
    )


class ArtifactKindEntry(TypedDict):
    """Discovery data for one implemented artifact kind."""

    kind: ArtifactKindName
    title: str
    renderer_profile: str
    renderer_build: str
    spec_schema: dict[str, object]
    payload_schema: dict[str, object]


def kind_catalogue() -> list[ArtifactKindEntry]:
    """Describe every implemented kind, and its schemas."""
    return [
        {
            "kind": kind,
            "title": title,
            "renderer_profile": RENDERER_PROFILE,
            "renderer_build": PAYLOAD_SCHEMA_BUILD,
            "spec_schema": model.model_json_schema(),
            "payload_schema": payload.model_json_schema(),
        }
        for kind, model, payload, title, _ in KIND_REGISTRY
    ]
