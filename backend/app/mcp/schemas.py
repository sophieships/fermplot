"""Transport shapes the tools accept; the API's own models stay the authority.

These mirror ``app.schemas.scientific_queries`` and ``app.schemas.artifact_templates``
field for field, without their cross-field validators: a selection the API refuses comes
back as a structured 422 rather than being judged twice. ``tests/test_mcp_adapter.py``
holds each mirror to its API model's JSON schema.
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
from app.schemas.common import Closed, StrictNumber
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
    start_hours: StrictNumber | None = None
    end_hours: StrictNumber | None = None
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


DraftKey = Annotated[str, Field(pattern=IDEMPOTENCY_KEY_PATTERN.pattern)]
TemplateKey = Annotated[str, Field(pattern=TEMPLATE_KEY_PATTERN, max_length=TEMPLATE_KEY_MAX)]
