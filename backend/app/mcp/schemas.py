"""Transport shapes the tools accept; the API's own models stay the authority.

These mirror ``app.schemas.scientific_queries``, ``app.schemas.artifact_templates``, the
artifact specs of ``app.schemas.artifacts`` and ``BoardCreate`` of ``app.schemas.boards``
field for field, without their cross-field validators: a selection the API refuses comes
back as a structured 422 rather than being judged twice. ``tests/test_mcp_adapter.py``
and ``tests/test_mcp_artifact_tools.py`` hold each mirror to its API model's JSON schema.
"""

from __future__ import annotations

import math
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.core.listing import MAX_OFFSET
from app.core.quality import MeasurementQuality
from app.core.run_status import RunStatus
from app.kernel.wire import IDEMPOTENCY_KEY_PATTERN
from app.core.experiment_status import ExperimentStatus
from app.schemas.common import Closed
from app.schemas.prepared_study import MatrixControls

SeriesRepresentation = Literal["acquisition-v1"]

SELECTION_MAX_RUNS = 512
SELECTION_MAX_METRICS = 64
SELECTION_MAX_RESPONSES = 64
SERIES_DEFAULT_POINT_BUDGET = 1_000
SERIES_RUN_LIMIT = 12
PAGE_DEFAULT = 50
TITLE_MAX = 200
NARRATIVE_TEXT_MAX = 2000
DISCOVERY_PAGE_MAX = 100
RUN_ID_FILTER_MAX = 200
NARRATIVE_LABEL_MAX = 120
CAPTION_MAX = 500
BOARD_ITEM_LIMIT = 24
CURSOR_MAX = 512
METRIC_CODE_MAX = 50
ITEM_KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
# One catalogue key as ``StarterTemplate.key`` spells it in ``app/services/artifact_templates.py``
# (``run-comparison:v1``): a lowercase hyphenated name, a colon and a version. No character in
# it is a path, query, fragment or percent-encoding separator, so a key can name a template
# and nothing else about the request.
TEMPLATE_KEY_PATTERN = r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*:v[1-9][0-9]*$"
TEMPLATE_KEY_MAX = 64


class SeriesQuery(Closed):
    """Explicit ordered runs, metric UUIDs and optional acquisition bindings."""

    kind: Literal["series"]
    series_representation: SeriesRepresentation
    run_ids: list[UUID] = Field(min_length=1, max_length=SELECTION_MAX_RUNS)
    metric_ids: list[UUID] | None = Field(default=None, max_length=SELECTION_MAX_METRICS)
    acquisition_ids: list[UUID] | None = Field(default=None, max_length=SELECTION_MAX_RUNS)
    alignment: Literal["relative", "absolute"] = "relative"
    event_anchor: str | None = Field(default=None, min_length=1, max_length=120)
    phase_filter: str | None = Field(default=None, min_length=1, max_length=120)
    start_hours: float | None = None
    end_hours: float | None = None
    quality: list[MeasurementQuality] | None = Field(default=None, min_length=1)
    point_budget: int = SERIES_DEFAULT_POINT_BUDGET
    include_events: bool = False
    include_phases: bool = False

    @model_validator(mode="after")
    def _finite_bounds(self) -> SeriesQuery:
        """Refuse a non-finite bound here, because JSON cannot carry it to the API.

        Raises:
            ValueError: A bound is NaN or infinite.
        """
        for name, bound in (("start_hours", self.start_hours), ("end_hours", self.end_hours)):
            if bound is not None and not math.isfinite(bound):
                raise ValueError(f"{name} must be finite")
        return self


class PreparedQuery(Closed):
    """Explicit study, response and run selection shared by response and table reads."""

    experiment_id: UUID
    response_ids: list[UUID] | None = Field(
        default=None, min_length=1, max_length=SELECTION_MAX_RESPONSES
    )
    run_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=SELECTION_MAX_RUNS)
    reference_run_ids: list[UUID] = Field(
        default_factory=list, max_length=SELECTION_MAX_RESPONSES
    )
    limit: int = PAGE_DEFAULT
    offset: int = Field(default=0, ge=0, le=MAX_OFFSET)


class ResponsesQuery(PreparedQuery):
    """Retained scalar cells for an explicit cohort, without design columns."""

    kind: Literal["responses"]


class TableQuery(PreparedQuery, MatrixControls):
    """One approved matrix page with its planned context columns."""

    kind: Literal["table"]
    sort_response_id: UUID | None = None
    direction: Literal["asc", "desc"] = "asc"


ScientificQuery = Annotated[
    SeriesQuery | ResponsesQuery | TableQuery,
    Field(discriminator="kind"),
]


class TemplateBindings(Closed):
    """Complete typed bindings for one template; ids and bounded text, never a spec.

    Every slot a template can declare is a field here, so a binding carries no free-form
    JSON and a template that does not declare a slot refuses one that is supplied.
    """

    run_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=SERIES_RUN_LIMIT)
    acquisition_ids: list[UUID] | None = Field(
        default=None, min_length=1, max_length=SELECTION_MAX_RUNS
    )
    metric_id: UUID | None = None
    experiment_id: UUID | None = None
    response_id: UUID | None = None
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_MAX)
    narrative: str | None = Field(default=None, min_length=1, max_length=NARRATIVE_TEXT_MAX)


class ExperimentSearch(Closed):
    """Bounded study discovery: the same filters the workspace experiment list takes."""

    search: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="Case-insensitive substring matched against each study's name, "
        "description, objective and program.",
    )
    status: ExperimentStatus | None = Field(
        default=None, description="Return only studies in this lifecycle status."
    )
    limit: int = Field(
        default=25, ge=1, le=DISCOVERY_PAGE_MAX, description="Studies per page, newest first."
    )
    offset: int = Field(
        default=0, ge=0, le=MAX_OFFSET, description="Studies to skip before this page."
    )


class RunSearch(Closed):
    """Bounded run discovery: explicit ids, a study, a text search or a status set.

    Every filter given must match; a run is returned only when it passes all of them.
    """

    run_ids: list[UUID] | None = Field(
        default=None,
        min_length=1,
        max_length=RUN_ID_FILTER_MAX,
        description="Return only these runs; ids this credential cannot see are absent.",
    )
    experiment_id: UUID | None = Field(
        default=None, description="Return only runs assigned to this study."
    )
    search: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
        description="Case-insensitive substring matched against each run's name and "
        "description.",
    )
    statuses: list[Literal[*RunStatus]] | None = Field(
        default=None,
        min_length=1,
        max_length=8,
        description="Return only runs in any of these statuses. Without it, archived runs "
        "are left out and every other status is returned.",
    )
    limit: int = Field(default=25, ge=1, le=DISCOVERY_PAGE_MAX, description="Runs per page.")
    offset: int = Field(
        default=0, ge=0, le=MAX_OFFSET, description="Runs to skip before this page."
    )


class TextNode(Closed):
    """Literal narrative text; never markup, a URL or an expression."""

    type: Literal["text"]
    value: str = Field(min_length=1, max_length=NARRATIVE_TEXT_MAX)


class EmphasisNode(Closed):
    """Emphasised literal text, rendered as emphasis or strong emphasis."""

    type: Literal["emphasis"]
    strong: bool = False
    value: str = Field(min_length=1, max_length=NARRATIVE_TEXT_MAX)


class CodeNode(Closed):
    """Inline literal code, rendered verbatim and never evaluated."""

    type: Literal["code"]
    value: str = Field(min_length=1, max_length=NARRATIVE_TEXT_MAX)


class CitationNode(Closed):
    """A citation to one saved materialization, as find_artifacts or a draft reports it."""

    type: Literal["citation"]
    materialization_id: UUID
    label: str | None = Field(default=None, min_length=1, max_length=NARRATIVE_LABEL_MAX)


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


class ListNode(Closed):
    """One ordered or unordered list of literal inline items."""

    type: Literal["list"]
    ordered: bool = False
    items: list[list[NarrativeInline]] = Field(min_length=1, max_length=64)


NarrativeBlock = Annotated[HeadingNode | ParagraphNode | ListNode, Field(discriminator="type")]


class TimeseriesSpec(Closed):
    """An overlay chart: one series query over explicit runs and metrics."""

    kind: Literal["timeseries:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    query: SeriesQuery


class ResponseTableSpec(Closed):
    """One page of a study's prepared response matrix."""

    kind: Literal["response_table:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    query: TableQuery


class KpiSpec(Closed):
    """One approved summary statistic of one study response, scoped by block and role."""

    kind: Literal["kpi:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    query: TableQuery
    response_id: UUID
    statistic: Literal[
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
    block_label: str | None = Field(default=None, min_length=1, max_length=NARRATIVE_LABEL_MAX)
    sample_role: Literal["treatment", "control"] | None = None


class MarkdownSpec(Closed):
    """A declarative narrative whose citations name saved materializations."""

    kind: Literal["markdown:v1"]
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    blocks: list[NarrativeBlock] = Field(min_length=1, max_length=128)


ArtifactSpec = Annotated[
    TimeseriesSpec | ResponseTableSpec | KpiSpec | MarkdownSpec, Field(discriminator="kind")
]


class BoardItemLayout(Closed):
    """Bounded placement of one item: twelve columns wide, up to four rows tall."""

    column_span: int = Field(default=12, ge=1, le=12)
    row_span: int = Field(default=1, ge=1, le=4)


class BoardCitationWrite(Closed):
    """One narrative citation: the same-board item that shows the evidence, and its pin."""

    evidence_item_key: str = Field(
        pattern=ITEM_KEY_PATTERN,
        description="item_key of the item on this board that shows the cited artifact.",
    )
    materialization_id: UUID = Field(
        description="The materialization the narrative's citation node names."
    )


class BoardItemWrite(Closed):
    """One placed artifact with rendered evidence; its position is its place in the list."""

    item_key: str = Field(pattern=ITEM_KEY_PATTERN)
    artifact_id: UUID
    binding: Literal["current", "pinned"] = "current"
    pinned_materialization_id: UUID | None = None
    caption: str | None = Field(default=None, min_length=1, max_length=CAPTION_MAX)
    layout: BoardItemLayout = BoardItemLayout()
    detached: bool = False
    citations: list[BoardCitationWrite] = Field(
        default_factory=list,
        max_length=256,
        description="Only on a markdown:v1 item: one entry per materialization its narrative "
        "cites, no more and no fewer.",
    )


class BoardCreate(Closed):
    """A draft board: its title, arrangement and ordered items with unique keys."""

    title: str = Field(min_length=1, max_length=TITLE_MAX)
    mode: Literal["grid", "document"]
    items: list[BoardItemWrite] = Field(default_factory=list, max_length=BOARD_ITEM_LIMIT)


ARTIFACT_IDENTITIES = frozenset({"artifact_id", "materialization_id"})


class ArtifactSearch(Closed):
    """One artifact, one saved materialization, or a page of artifacts under filters."""

    artifact_id: UUID | None = Field(
        default=None,
        description="Read this artifact with its head definition and head evidence. Give "
        "it alone.",
    )
    materialization_id: UUID | None = Field(
        default=None,
        description="Read this exact saved evidence, such as a citation's. Give it alone.",
    )
    kind: Literal["timeseries:v1", "response_table:v1", "kpi:v1", "markdown:v1"] | None = (
        Field(default=None, description="Return only artifacts of this kind.")
    )
    state: Literal["active", "archived"] | None = Field(
        default=None, description="Return only artifacts in this state."
    )
    freshness: Literal["fresh", "stale", "unavailable"] | None = Field(
        default=None, description="Return only artifacts whose head evidence is in this state."
    )
    limit: int = Field(
        default=25, ge=1, le=DISCOVERY_PAGE_MAX, description="Artifacts per page, newest first."
    )
    cursor: str | None = Field(
        default=None,
        min_length=1,
        max_length=CURSOR_MAX,
        description="next_cursor of the previous page under the same filters.",
    )

    @model_validator(mode="after")
    def _one_read(self) -> ArtifactSearch:
        """Refuse an identity combined with anything else, since each names its own route.

        Raises:
            ValueError: artifact_id or materialization_id is given with another field.
        """
        if ARTIFACT_IDENTITIES & self.model_fields_set and len(self.model_fields_set) > 1:
            raise ValueError("artifact_id or materialization_id is given alone")
        return self


DraftKey = Annotated[str, Field(pattern=IDEMPOTENCY_KEY_PATTERN.pattern)]
TemplateKey = Annotated[str, Field(pattern=TEMPLATE_KEY_PATTERN, max_length=TEMPLATE_KEY_MAX)]
MetricCode = Annotated[
    str, Field(min_length=1, max_length=METRIC_CODE_MAX, pattern=r"^[^,]+$")
]

TEMPLATE_KEY_DESCRIPTION = (
    "Starter template key as list_templates reports it, for example `run-comparison:v1`."
)
BINDINGS_DESCRIPTION = (
    "A value for every required slot the template declares in list_templates, and no slot "
    "it does not declare."
)
SPEC_DESCRIPTION = (
    "The artifact definition; `kind` selects timeseries:v1 (a series query overlay), "
    "response_table:v1 (a study matrix page), kpi:v1 (one statistic of one response) or "
    "markdown:v1 (a narrative whose citation nodes name materializations)."
)
