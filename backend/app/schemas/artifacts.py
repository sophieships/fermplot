"""Closed artifact definitions, sanitized narrative, saved payloads and freshness."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from app.core.artifact_vocabulary import (
    ArtifactEdgeKindName,
    ArtifactKindName,
    ArtifactManifestKindName,
    ArtifactState,
    AttributionCredentialKind,
    AttributionPrincipalType,
)
from app.core.job_status import JobStateName
from app.core.quality import MeasurementQuality
from app.schemas._series_coordinates import validate_series_coordinates
from app.schemas.artifact_choices import ArtifactChoiceEvidence
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import (
    Closed,
    CommandReceiptRead,
    Digest,
    FiniteFloat,
    ResponseModel,
    Revision,
    allow_omitted_response_fields,
)
from app.schemas.prepared_study import MATRIX_CONTROL_FIELDS, PreparedStudy, SampleRole
from app.schemas.runs import ProcessPhaseRead, RunEventSummary
from app.schemas.scientific_queries import (
    CompareCapture,
    QueryMissingSeries,
    QueryRevision,
    QueryRunContext,
    SeriesQuery,
    TableQuery,
)
from app.schemas.series import (
    ObservationOrigin,
    SeriesDescriptor,
    SeriesFrame,
    SeriesRepresentation,
)

DataState = Literal["fresh", "stale", "unavailable"]
DefinitionState = Literal["current", "older_version"]
RenderState = Literal["supported", "unsupported"]
PreparationMode = Literal["inline", "async"]
KpiStatistic = Literal[
    "run_count",
    "minimum",
    "median",
    "maximum",
    "mean",
    "eligible_count",
    "candidate_count",
    "below_range_count",
    "within_range_count",
    "above_range_count",
]
DataStateReason = Literal[
    "run_changed",
    "catalogue_changed",
    "context_changed",
    "condition_changed",
    "spec_changed",
    "method_changed",
    "resolver_changed",
    "plan_changed",
    "result_changed",
    "run_archived",
    "experiment_archived",
    "source_removed",
    "citation_removed",
]

RENDERER_PROFILE = "interactive-v1"
PAYLOAD_SCHEMA_BUILD = "artifact-payload-1"
SUPPORTED_RENDERER_PROFILES = frozenset({RENDERER_PROFILE})
SUPPORTED_PAYLOAD_BUILDS = frozenset({PAYLOAD_SCHEMA_BUILD})
NARRATIVE_BYTES = 16 * 1024
ARTIFACT_PAGE_MAX = 100
TITLE_MAX = 200


class TextNode(Closed):
    """Literal narrative text; never markup, a URL or an expression."""

    type: Literal["text"]
    value: str = Field(min_length=1, max_length=2000)


class EmphasisNode(Closed, ResponseModel):
    """Emphasised literal text, rendered as emphasis or strong emphasis."""

    type: Literal["emphasis"]
    strong: bool = False
    value: str = Field(min_length=1, max_length=2000)


class CodeNode(Closed):
    """Inline literal code, rendered verbatim and never evaluated."""

    type: Literal["code"]
    value: str = Field(min_length=1, max_length=2000)


class CitationNode(Closed, ResponseModel):
    """A citation to one frozen materialization the author wrote this text against."""

    type: Literal["citation"]
    materialization_id: UUID
    label: str | None = Field(default=None, min_length=1, max_length=120)


NarrativeInline = Annotated[
    TextNode | EmphasisNode | CodeNode | CitationNode, Field(discriminator="type")
]


class HeadingNode(Closed):
    """One section heading of bounded depth."""

    type: Literal["heading"]
    level: int = Field(ge=1, le=4)
    content: list[NarrativeInline] = Field(min_length=1, max_length=64)


class ParagraphNode(Closed):
    """One paragraph of literal inline content."""

    type: Literal["paragraph"]
    content: list[NarrativeInline] = Field(min_length=1, max_length=256)


class ListNode(Closed, ResponseModel):
    """One ordered or unordered list of literal inline items."""

    type: Literal["list"]
    ordered: bool = False
    items: list[list[NarrativeInline]] = Field(min_length=1, max_length=64)


NarrativeBlock = Annotated[HeadingNode | ParagraphNode | ListNode, Field(discriminator="type")]


class TimeseriesSpec(Closed, ResponseModel):
    """A saved bounded series selection and the presentation it is captured under."""

    model_config = ConfigDict(json_schema_extra=allow_omitted_response_fields("compare_capture"))

    kind: Literal["timeseries:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    query: SeriesQuery
    compare_capture: CompareCapture | None = Field(
        default=None, exclude_if=lambda capture: capture is None
    )


class ResponseTableSpec(Closed, ResponseModel):
    """A saved prepared matrix selection and the page it is captured under."""

    kind: Literal["response_table:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    query: TableQuery


@choice_bearing()
class KpiSpec(Closed, ResponseModel):
    """One approved summary statistic of one response, scoped by block and role.

    ``statistic`` names a value the prepared study summary already computes. There is no
    expression, formula or second calculator: the artifact selects a published number
    and pins the scalars that contributed to it.
    """

    kind: Annotated[Literal["kpi:v1"], NotAChoice("Identifies the artifact format.")]
    schema_version: Annotated[Literal[1], NotAChoice("Identifies the schema version.")] = 1
    title: Annotated[str, NotAChoice("Names the artifact.")] = Field(
        min_length=1, max_length=TITLE_MAX
    )
    query: TableQuery
    response_id: UUID
    statistic: KpiStatistic
    block_label: str | None = Field(default=None, min_length=1, max_length=120)
    sample_role: Literal["treatment", "control"] | None = None

    @model_validator(mode="after")
    def _role_needs_a_statistic_it_has(self) -> "KpiSpec":
        """Role-scoped statistics exist only for the descriptive five, not for counts."""
        if any(getattr(self.query, field) is not None for field in MATRIX_CONTROL_FIELDS):
            raise ValueError("KPI summaries do not accept matrix controls")
        counts = {"eligible_count", "candidate_count"}
        ranges = {"below_range_count", "within_range_count", "above_range_count"}
        if self.sample_role is not None and self.statistic in counts | ranges:
            raise ValueError("A role-scoped KPI names a descriptive statistic")
        return self


class MarkdownSpec(Closed, ResponseModel):
    """A sanitized declarative narrative and the evidence its citations name."""

    kind: Literal["markdown:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    blocks: list[NarrativeBlock] = Field(min_length=1, max_length=128)


ArtifactSpec = Annotated[
    TimeseriesSpec | ResponseTableSpec | KpiSpec | MarkdownSpec, Field(discriminator="kind")
]


class RunConditionEvidence(Closed):
    """A run's frozen condition identity, display label and per-factor level order."""

    key: str = Field(min_length=1)
    label: str = Field(min_length=1)
    order: list[FiniteFloat | str] = Field(min_length=1)


class SeriesEvidence(Closed):
    """One frozen sparse series with equal-length coordinates and its own counts.

    ``series_id`` is stored rather than derived, so a saved payload validates on read
    without recomputing an identity from reserialized floats. ``run_label`` is the run's
    name as it stood at capture, because how the evidence was labelled is part of what
    was materialized: renaming a run afterwards must not relabel a saved chart.
    """

    series_id: str
    descriptor: SeriesDescriptor
    run_id: UUID
    run_label: str
    run_condition: RunConditionEvidence | None = None
    variable_name: str
    variable_display_name: str
    unit: str | None
    observation_origins: list[ObservationOrigin]
    times: list[FiniteFloat]
    timestamps: list[datetime | None]
    values: list[FiniteFloat]
    qualities: list[MeasurementQuality]
    gap_after: list[bool]
    median_interval_hours: FiniteFloat | None
    original_point_count: int = Field(ge=0)
    retained_point_count: int = Field(ge=0)
    excluded_point_count: int = Field(ge=0)
    frame: SeriesFrame
    anchor_event_type: str | None

    @model_validator(mode="after")
    def _coordinates_correspond(self) -> "SeriesEvidence":
        """Refuse a saved series whose coordinates, order or counts disagree."""
        validate_series_coordinates(self)
        return self

    @model_serializer(mode="wrap")
    def _omit_uncaptured(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        """Preserve the stored digest of a series without a captured condition field."""
        data: dict[str, object] = handler(self)
        if "run_condition" not in self.model_fields_set:
            del data["run_condition"]
        return data


class SourceEvidence(Closed):
    """One retained source the saved series was parsed from, with its frozen digest.

    Only source-backed observations pin a source. A manually entered point carries its
    own ``manual_entry`` origin and its entry identity instead, which is the whole of
    what a manual observation can be verified against.
    """

    data_source_id: UUID
    sha256: Digest


class SeriesPayload(Closed):
    """Exact retained series evidence, as the renderer receives it."""

    kind: Literal["timeseries:v1"]
    schema_version: Literal[1] = 1
    sources: list[SourceEvidence]
    series_representation: SeriesRepresentation
    catalog_fingerprint: Digest
    catalogue_epoch: str
    input_revisions: list[QueryRevision]
    runs: list[QueryRunContext]
    reduction_algorithm: Literal["minmax"]
    reduction_version: int
    point_budget: int
    discovered_series: int = Field(ge=0)
    original_point_count: int = Field(ge=0)
    retained_point_count: int = Field(ge=0)
    excluded_point_count: int = Field(ge=0)
    series: list[SeriesEvidence]
    missing_series: list[QueryMissingSeries]
    quality_filter: list[MeasurementQuality]
    events: dict[UUID, list[RunEventSummary]] | None = None
    phases: dict[UUID, list[ProcessPhaseRead]] | None = None
    compare_capture: CompareCapture | None = Field(
        default=None, exclude_if=lambda capture: capture is None
    )


class ResponseTablePayload(Closed):
    """Exact frozen prepared matrix page, its cohort totals and its scalar pins."""

    kind: Literal["response_table:v1"]
    schema_version: Literal[1] = 1
    matrix: PreparedStudy


class KpiContributor(Closed):
    """One eligible run whose retained scalar contributed to the reported value.

    ``run_label``, ``sample_role`` and ``block_label`` are the run's name and planned unit
    as they stood at capture; a null role means the run had no planned unit. A KPI frozen
    before contributors carried them leaves them out, and serializes without them so its
    stored payload hash still holds.
    """

    run_id: UUID
    run_label: str | None = None
    sample_role: SampleRole | None = None
    block_label: str | None = None
    value: FiniteFloat
    analysis_run_id: UUID
    analysis_result_id: UUID
    input_manifest_id: UUID

    @model_serializer(mode="wrap")
    def _omit_uncaptured(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data: dict[str, object] = handler(self)
        for name in ("run_label", "sample_role", "block_label"):
            if name not in self.model_fields_set:
                del data[name]
        return data


class KpiPayload(Closed):
    """One named statistic, its declared scope, denominators and contributing pins."""

    kind: Literal["kpi:v1"]
    schema_version: Literal[1] = 1
    response_id: UUID
    response_label: str
    objective: str
    statistic: KpiStatistic
    block_label: str | None
    all_blocks: Literal[True] | None = Field(default=None, exclude_if=lambda value: value is None)
    sample_role: SampleRole | None
    value: FiniteFloat | None
    unit_symbol: str | None
    candidate_count: int = Field(ge=0)
    eligible_count: int = Field(ge=0)
    exclusions: dict[str, int]
    contributors: list[KpiContributor]


class ResolvedCitation(Closed):
    """One citation resolved to the frozen evidence it was written against."""

    materialization_id: UUID
    artifact_id: UUID
    version_id: UUID
    label: str | None
    payload_hash: Digest


class MarkdownPayload(Closed):
    """Sanitized narrative with every citation frozen to an exact materialization."""

    kind: Literal["markdown:v1"]
    schema_version: Literal[1] = 1
    blocks: list[NarrativeBlock]
    citations: list[ResolvedCitation]
    narrative_bytes: int = Field(ge=1, le=NARRATIVE_BYTES)


ArtifactPayload = Annotated[
    SeriesPayload | ResponseTablePayload | KpiPayload | MarkdownPayload,
    Field(discriminator="kind"),
]


class ArtifactFreshness(Closed, ResponseModel):
    """Three independent axes; reasons are only reported after full authorization."""

    data_state: DataState
    definition_state: DefinitionState
    render_state: RenderState
    reasons: list[DataStateReason] = Field(default_factory=list)


class ArtifactKindRead(Closed, ResponseModel):
    """Immutable code-owned discovery of one artifact kind."""

    kind: ArtifactKindName
    title: str
    spec_schema_version: Literal[1] = 1
    payload_schema_version: Literal[1] = 1
    renderer_profile: str
    renderer_build: str
    supports_async_preparation: bool
    spec_schema: dict
    payload_schema: dict


class ArtifactKindsRead(Closed, ResponseModel):
    """Every artifact kind this build implements."""

    schema_version: Literal[1] = 1
    kinds: list[ArtifactKindRead]


class ArtifactAttribution(Closed):
    """Safe identity of whoever authored a definition, never a credential."""

    principal_id: UUID
    principal_type: AttributionPrincipalType
    actor_name: str
    credential_kind: AttributionCredentialKind


class ArtifactVersionRead(Closed):
    """One immutable definition of an artifact."""

    id: UUID
    artifact_id: UUID
    kind: ArtifactKindName
    version_number: int = Field(ge=1)
    title: str
    definition_hash: Digest
    spec: ArtifactSpec
    author: ArtifactAttribution
    created_at: datetime


class ArtifactDependencyRead(Closed, ResponseModel):
    """One normalized dependency edge, exposed as safe identities and digests."""

    edge_kind: ArtifactEdgeKindName
    run_id: UUID | None = None
    acquisition_id: UUID | None = None
    data_source_id: UUID | None = None
    source_sha256: str | None = None
    experiment_id: UUID | None = None
    response_id: UUID | None = None
    spec_version_id: UUID | None = None
    analysis_run_id: UUID | None = None
    analysis_result_id: UUID | None = None
    scientific_input_manifest_id: UUID | None = None
    materialization_id: UUID | None = None
    data_revision: int | None = None
    context_revision: int | None = None
    catalogue_epoch: int | None = None
    digest: str | None = None


class ArtifactManifestRead(Closed, ResponseModel):
    """Frozen input identity of one materialization and its ordered edges."""

    id: UUID
    manifest_kind: ArtifactManifestKindName
    schema_version: Literal[1] = 1
    root_sha256: Digest
    selection: dict
    catalog_fingerprint: str | None
    catalogue_epoch: int | None
    discovered_series_count: int | None
    original_point_count: int | None
    retained_point_count: int | None
    reduction_algorithm: str | None
    reduction_version: int | None
    dependencies: list[ArtifactDependencyRead]


class ArtifactMaterializationRead(Closed):
    """Exact saved evidence, its hashes and the inputs it was captured from."""

    id: UUID
    artifact_id: UUID
    version_id: UUID
    payload: dict
    payload_bytes: int = Field(ge=1)
    payload_hash: Digest
    presentation_hash: Digest
    input_vector_hash: Digest
    warnings: list[dict]
    renderer_profile: str
    renderer_build: str
    captured_at: datetime
    created_at: datetime
    input_manifest: ArtifactManifestRead
    freshness: ArtifactFreshness
    choice_evidence: Annotated[
        ArtifactChoiceEvidence | None, NotAChoice("Reports pinned choices.")
    ] = Field(default=None, exclude_if=lambda evidence: evidence is None)


class ArtifactScope(Closed):
    """What the head definition names, counted; ``None`` where it names none explicitly."""

    run_count: int | None = Field(ge=1)
    metric_count: int | None = Field(ge=1)
    response_count: int | None = Field(ge=1)
    citation_count: int | None = Field(ge=1)


class ArtifactRead(Closed):
    """One artifact identity with its current definition and evidence pointers."""

    id: UUID
    kind: ArtifactKindName
    title: str
    state: ArtifactState
    record_revision: int = Field(ge=1)
    version_count: int = Field(ge=0)
    head_version_id: UUID | None
    head_materialization_id: UUID | None
    creator: ArtifactAttribution
    created_at: datetime
    archived_at: datetime | None
    freshness: ArtifactFreshness | None
    scope: ArtifactScope | None


class ArtifactPage(Closed, ResponseModel):
    """One page of artifacts with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[ArtifactRead]
    next_cursor: str | None


class ArtifactVersionPage(Closed, ResponseModel):
    """One page of an artifact's definition history with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[ArtifactVersionRead]
    next_cursor: str | None


class ArtifactDetail(Closed, ResponseModel):
    """One artifact with its head definition and head evidence resolved."""

    schema_version: Literal[1] = 1
    artifact: ArtifactRead
    head_version: ArtifactVersionRead | None
    head_materialization: ArtifactMaterializationRead | None


class ArtifactPreviewRequest(Closed):
    """Prepare bounded ephemeral evidence for an unsaved definition."""

    spec: ArtifactSpec


class ArtifactPreviewRead(Closed, ResponseModel):
    """Ephemeral evidence and diagnostics; no artifact, version or domain row exists."""

    schema_version: Literal[1] = 1
    kind: ArtifactKindName
    definition_hash: Digest
    input_vector_hash: Digest
    payload: dict
    payload_bytes: int = Field(ge=1)
    warnings: list[dict]
    renderer_profile: str
    renderer_build: str
    captured_at: datetime


class ArtifactCreate(Closed):
    """Create a draft artifact and its first definition."""

    spec: ArtifactSpec
    preparation: PreparationMode = "inline"


class ArtifactVersionCreate(Closed):
    """Publish a new definition of an existing artifact."""

    spec: ArtifactSpec
    preparation: PreparationMode = "inline"


class ArtifactRefresh(Closed):
    """Re-materialize the current definition against current inputs."""

    preparation: PreparationMode = "inline"


class ArtifactRequestRead(Closed):
    """One durable asynchronous materialization request and its terminal outcome."""

    id: UUID
    artifact_id: UUID
    target_version_id: UUID
    kind: ArtifactKindName
    state: JobStateName
    failure_code: str | None
    attempt_count: int = Field(ge=0, le=3)
    materialization_id: UUID | None
    control_revision: int = Field(ge=1)
    cancel_requested_at: datetime | None
    created_at: datetime
    finished_at: datetime | None


class ArtifactRequestPage(Closed, ResponseModel):
    """One page of materialization requests with a stable scoped cursor."""

    schema_version: Literal[1] = 1
    items: list[ArtifactRequestRead]
    next_cursor: str | None


class ArtifactResultRead(Closed):
    """Stable reference to the committed result at the original commit."""

    kind: Literal["artifact", "artifact_request"]
    id: UUID
    record_revision: Revision


class ArtifactReceiptRead(CommandReceiptRead[ArtifactResultRead], Closed):
    """Reference-only receipt shared by first execution and retained replay."""
