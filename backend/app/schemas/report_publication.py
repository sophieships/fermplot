"""The frozen publication manifest: the exact document an edition renders.

A publication pins every item to one immutable materialization and carries that
materialization's frozen payload, so rendering never reads a current artifact head. The
manifest is closed and self-checking: pinned hashes must match the frozen payloads, the
shared dependencies every item consumed must agree, and the document limits of the
publication contract are enforced on read as well as on write.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.core.artifact_vocabulary import TITLE_MAX, ArtifactKindName
from app.core.digests import ARTIFACT_V1, canonical_bytes, canonical_digest, payload_digest
from app.core.payload_limits import REPORT_CHART_PANEL_LIMIT
from app.models.domain import (
    REPORT_ITEM_LIMIT,
    REPORT_RETAINED_POINT_LIMIT,
)
from app.schemas.artifact_kpi import KpiPayload
from app.schemas.artifacts import (
    ArtifactAttribution,
    ArtifactPayload,
    ResponseTablePayload,
    SeriesPayload,
)
from app.schemas.common import Closed, Digest, Revision
from app.schemas.prepared_study import SampleRole
from app.schemas.publication_layout import PublicationLayout
from app.schemas.scientific_queries import QueryRevision
from app.schemas.treatment_comparison_artifacts import TreatmentComparisonPayload

PUBLICATION_RENDERER_PROFILE = "publication-v1"
SOURCE_PIN_LIMIT = 1024
RUN_PIN_LIMIT = 512
CONTEXT_PIN_LIMIT = 12
PAYLOAD_BYTES_MAX = 16 * 1024 * 1024
CAPTION_MAX = 500
ITEM_KEY_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"

AcknowledgementSubject = Literal["narrative", "sources_and_quality", "warnings", "pins"]
REQUIRED_ACKNOWLEDGEMENTS: frozenset[AcknowledgementSubject] = frozenset(
    {"narrative", "sources_and_quality", "warnings", "pins"}
)


class ManifestWarning(Closed):
    """One warning the publisher saw and acknowledged, kept beside the evidence."""

    code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=500)
    item_key: str | None = Field(default=None, pattern=ITEM_KEY_PATTERN)
    detail: dict[str, object] = Field(default_factory=dict)


class ManifestCitation(Closed):
    """One narrative citation resolved to the exact evidence the same edition pinned."""

    evidence_item_key: str = Field(pattern=ITEM_KEY_PATTERN)
    artifact_id: UUID
    version_id: UUID
    materialization_id: UUID
    payload_hash: Digest
    label: str | None = Field(default=None, min_length=1, max_length=120)


class ManifestCoverage(Closed):
    """How many response-table cells carry a retained result and how many are missing."""

    cells: int = Field(ge=0)
    cells_with_result: int = Field(ge=0)
    cells_missing: int = Field(ge=0)


class PublicationItem(Closed):
    """One ordered pin to an exact materialization, with the frozen payload it carries."""

    position: int = Field(ge=0, lt=REPORT_ITEM_LIMIT)
    item_key: str = Field(pattern=ITEM_KEY_PATTERN)
    artifact_id: UUID
    version_id: UUID
    materialization_id: UUID
    kind: ArtifactKindName
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    caption: str | None = Field(default=None, min_length=1, max_length=CAPTION_MAX)
    layout: PublicationLayout = PublicationLayout()
    definition_hash: Digest
    payload_hash: Digest
    presentation_hash: Digest
    input_vector_hash: Digest
    payload: ArtifactPayload
    warnings: list[ManifestWarning] = Field(max_length=64)
    captured_renderer_profile: str = Field(min_length=1, max_length=32)
    captured_renderer_build: str = Field(min_length=1, max_length=64)
    captured_at: datetime
    input_manifest_id: UUID | None = None
    author: ArtifactAttribution | None = None
    authorship: Literal["human", "agent"] | None = None
    citations: list[ManifestCitation] = Field(default_factory=list, max_length=256)
    coverage: ManifestCoverage | None = None

    @model_validator(mode="after")
    def _payload_is_the_pinned_one(self) -> "PublicationItem":
        """Refuse a pin whose frozen payload is not the evidence its hash names."""
        if self.payload.kind != self.kind:
            raise ValueError("An item's payload must be of the item's kind")
        if payload_digest(self.payload.model_dump(mode="json")) != self.payload_hash:
            raise ValueError("An item's payload hash must match its frozen payload")
        if isinstance(self.payload, SeriesPayload) and not self.payload.series:
            raise ValueError("A timeseries item with no series cannot be published")
        if isinstance(self.payload, SeriesPayload) and not any(
            series.times for series in self.payload.series
        ):
            raise ValueError("A timeseries item must retain at least one point")
        if isinstance(self.payload, KpiPayload) and (
            not self.payload.has_result or self.payload.eligible_count == 0
        ):
            raise ValueError("A KPI with no eligible result cannot be published")
        if isinstance(self.payload, TreatmentComparisonPayload) and not self.payload.has_drawn_line:
            raise ValueError("A treatment comparison must draw at least one value")
        return self


class ContextPin(Closed):
    """One study whose context every consuming item read at this revision."""

    experiment_id: UUID
    context_revision: Revision


class ConditionPin(Closed):
    """The declared condition of one run at publication time."""

    run_id: UUID
    sample_role: SampleRole | None
    block_label: str | None = Field(default=None, min_length=1, max_length=120)


class SpecPin(Closed):
    """One response specification version the scalar evidence was computed under."""

    response_id: UUID
    spec_version_id: UUID
    spec_digest: Digest
    method: str = Field(min_length=1, max_length=64)


class SourcePin(Closed):
    """One original upload behind published evidence, by safe identity and digest."""

    data_source_id: UUID
    source_sha256: Digest


class PublicationEvidence(Closed):
    """The catalogue at publication and the resolved evidence dependencies of the edition."""

    runs: list[QueryRevision] = Field(max_length=RUN_PIN_LIMIT)
    catalogue_epoch: Revision
    catalog_fingerprint: Digest
    experiments: list[ContextPin] = Field(max_length=CONTEXT_PIN_LIMIT)
    conditions: list[ConditionPin] = Field(max_length=512)
    specs: list[SpecPin] = Field(max_length=12)
    sources: list[SourcePin] = Field(max_length=SOURCE_PIN_LIMIT)

    @model_validator(mode="after")
    def _identities_are_unique(self) -> "PublicationEvidence":
        """One revision per run and one pin per experiment, condition, spec and source."""
        for name, keys in (
            ("runs", [pin.run_id for pin in self.runs]),
            ("experiments", [pin.experiment_id for pin in self.experiments]),
            ("conditions", [pin.run_id for pin in self.conditions]),
            ("specs", [pin.spec_version_id for pin in self.specs]),
            ("sources", [pin.data_source_id for pin in self.sources]),
        ):
            if len(set(keys)) != len(keys):
                raise ValueError(f"Evidence {name} must name each identity once")
        return self

    def revision_of(self, run_id: UUID) -> str | None:
        """Return the pinned revision of ``run_id``, or None when the cohort lacks it."""
        for pin in self.runs:
            if pin.run_id == run_id:
                return pin.data_revision
        return None


class PublicationCounts(Closed):
    """Document totals the publisher accepted, re-derived from the items on read."""

    items: int = Field(ge=1, le=REPORT_ITEM_LIMIT)
    chart_panels: int = Field(ge=0, le=REPORT_CHART_PANEL_LIMIT)
    retained_points: int = Field(ge=0, le=REPORT_RETAINED_POINT_LIMIT)
    payload_bytes: int = Field(ge=1, le=PAYLOAD_BYTES_MAX)
    warnings: int = Field(ge=0)


class Acknowledgement(Closed):
    """One explicit human review of a subject the publication contract requires."""

    subject: AcknowledgementSubject
    acknowledged_by: ArtifactAttribution
    acknowledged_at: datetime


def chart_panels(payload: ArtifactPayload) -> int:
    """Count the panels the renderer draws.

    A time series has one per distinct variable and unit. A treatment comparison has those
    its display names.
    """
    if isinstance(payload, SeriesPayload):
        return len({(series.variable_name, series.unit) for series in payload.series})
    if isinstance(payload, TreatmentComparisonPayload):
        return len(payload.display.panel_ids)
    return 0


def retained_points(payload: ArtifactPayload) -> int:
    """Count the plotted positions a payload carries, drawn or not."""
    if isinstance(payload, SeriesPayload):
        return sum(len(series.times) for series in payload.series)
    if isinstance(payload, TreatmentComparisonPayload):
        return sum(len(line.mean) for line in payload.treatment_series)
    return 0


class PublicationManifest(Closed):
    """One immutable edition of a board, frozen for rendering."""

    schema_version: Literal[1] = 1
    manifest_kind: Literal["publication:v1"] = "publication:v1"
    publication_id: UUID
    workspace_id: UUID
    board_id: UUID
    board_revision: int = Field(ge=1)
    edition: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    items: list[PublicationItem] = Field(min_length=1, max_length=REPORT_ITEM_LIMIT)
    evidence: PublicationEvidence
    counts: PublicationCounts
    warnings: list[ManifestWarning] = Field(max_length=256)
    acknowledgements: list[Acknowledgement] = Field(min_length=4, max_length=4)
    authors: list[ArtifactAttribution] = Field(max_length=64)
    publisher: ArtifactAttribution
    published_at: datetime
    renderer_profile: Literal["publication-v1"] = PUBLICATION_RENDERER_PROFILE

    @model_validator(mode="after")
    def _items_are_ordered_and_distinct(self) -> "PublicationManifest":
        """Positions run 0..n-1 in order and item keys appear once."""
        if [item.position for item in self.items] != list(range(len(self.items))):
            raise ValueError("Items must be ordered by position from zero without gaps")
        keys = [item.item_key for item in self.items]
        if len(set(keys)) != len(keys):
            raise ValueError("Item keys must be unique")
        item_keys = set(keys)
        for warning in self.warnings:
            if warning.item_key is not None and warning.item_key not in item_keys:
                raise ValueError("A document warning may only name an item of this document")
        return self

    @model_validator(mode="after")
    def _shared_dependencies_agree(self) -> "PublicationManifest":
        """Check the pinned runs and contexts and the chronology of catalogue snapshots."""
        evidence = self.evidence
        for item in self.items:
            payload = item.payload
            consumed: list[tuple[UUID, str]] = []
            if isinstance(payload, SeriesPayload | TreatmentComparisonPayload):
                rows_fingerprint = (
                    payload.catalog_fingerprint
                    if isinstance(payload, SeriesPayload)
                    else payload.catalog_rows_fingerprint
                )
                if (
                    payload.catalogue_epoch == evidence.catalogue_epoch
                    and rows_fingerprint != evidence.catalog_fingerprint
                ):
                    raise ValueError(f"Item {item.item_key} read a different catalog")
                if int(payload.catalogue_epoch) > int(evidence.catalogue_epoch):
                    raise ValueError(
                        f"Item {item.item_key} was captured at a later catalogue epoch"
                    )
                if isinstance(payload, TreatmentComparisonPayload) and not any(
                    pin.experiment_id == payload.experiment.id
                    and pin.context_revision == payload.experiment.context_revision
                    for pin in evidence.experiments
                ):
                    raise ValueError(f"Item {item.item_key} read an unpinned study context")
                consumed = [(pin.run_id, pin.data_revision) for pin in payload.input_revisions]
            elif isinstance(payload, ResponseTablePayload):
                matrix = payload.matrix
                if int(matrix.catalogue_epoch) > int(evidence.catalogue_epoch):
                    raise ValueError(
                        f"Item {item.item_key} was captured at a later catalogue epoch"
                    )
                if not any(
                    pin.experiment_id == matrix.experiment_id
                    and pin.context_revision == matrix.context_revision
                    for pin in evidence.experiments
                ):
                    raise ValueError(f"Item {item.item_key} read an unpinned study context")
                consumed = [(row.id, row.data_revision) for row in matrix.rows]
            elif isinstance(payload, KpiPayload):
                for contributor in payload.contributors:
                    if evidence.revision_of(contributor.run_id) is None:
                        raise ValueError(f"Item {item.item_key} cites a run outside the cohort")
            for run_id, revision in consumed:
                pinned = evidence.revision_of(run_id)
                if pinned is None:
                    raise ValueError(f"Item {item.item_key} consumed a run outside the cohort")
                if pinned != revision:
                    raise ValueError(
                        f"Item {item.item_key} consumed run {run_id} at another revision"
                    )
        return self

    @model_validator(mode="after")
    def _counts_are_the_items(self) -> "PublicationManifest":
        """The accepted totals must be what the frozen items add up to."""
        for item in self.items:
            if isinstance(
                item.payload, SeriesPayload
            ) and item.payload.retained_point_count != retained_points(item.payload):
                raise ValueError("Payload retained point count must equal its series coordinates")
        derived = PublicationCounts(
            items=len(self.items),
            chart_panels=sum(chart_panels(item.payload) for item in self.items),
            retained_points=sum(retained_points(item.payload) for item in self.items),
            payload_bytes=sum(
                len(canonical_bytes(item.payload.model_dump(mode="json"), ARTIFACT_V1))
                for item in self.items
            ),
            warnings=len(self.warnings) + sum(len(item.warnings) for item in self.items),
        )
        if derived != self.counts:
            raise ValueError("Publication counts must equal the totals of the frozen items")
        return self

    @model_validator(mode="after")
    def _every_subject_is_acknowledged(self) -> "PublicationManifest":
        """Narrative, sources and quality, warnings and pins are each acknowledged once."""
        subjects = [acknowledgement.subject for acknowledgement in self.acknowledgements]
        if set(subjects) != REQUIRED_ACKNOWLEDGEMENTS or len(subjects) != len(set(subjects)):
            raise ValueError("Every review subject must be acknowledged exactly once")
        return self


def parse_manifest(document: bytes | str | dict[str, object]) -> PublicationManifest:
    """Validate a stored or transported manifest.

    The frozen payloads are strict JSON models, as the artifact service reads them from
    JSONB, so a Python document is validated through its canonical bytes rather than in
    Python mode.
    """
    if isinstance(document, dict):
        document = canonical_bytes(document, ARTIFACT_V1)
    return PublicationManifest.model_validate_json(document)


def manifest_digest(manifest: PublicationManifest) -> str:
    """Hash the whole frozen manifest under the artifact canonical JSON profile."""
    return canonical_digest(manifest.model_dump(mode="json"), ARTIFACT_V1)
