"""Arguments the tools take that no API request model describes.

Request bodies are the API's own models, imported from ``app.schemas`` where the tools are
registered. What stays here is what the API reads as query parameters, path segments or
headers: the discovery filters, the study design page, the draft key, the study revision an
edit names, the template key and the compare link's metric codes.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.core.artifact_vocabulary import ArtifactKindName, DataState
from app.core.experiment_status import ExperimentStatus
from app.core.listing import MAX_OFFSET
from app.core.run_status import RunStatusValue
from app.core.study_limits import PLANNING_LIMITS
from app.kernel.wire import IDEMPOTENCY_KEY_PATTERN
from app.schemas.artifacts import ARTIFACT_PAGE_MAX
from app.schemas.common import Closed

DISCOVERY_PAGE_MAX = 100
RUN_ID_FILTER_MAX = 200
CURSOR_MAX = 512
METRIC_CODE_MAX = 50
# One catalogue key as ``StarterTemplate.key`` spells it in ``app/services/starter_templates.py``
# (``run-comparison:v2``): a lowercase hyphenated name, a colon and a version. No character in
# it is a path, query, fragment or percent-encoding separator, so a key can name a template
# and nothing else about the request.
TEMPLATE_KEY_PATTERN = r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*:v[1-9][0-9]*$"
TEMPLATE_KEY_MAX = 64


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
        description="Case-insensitive substring matched against each run's name and description.",
    )
    statuses: list[RunStatusValue] | None = Field(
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


ARTIFACT_IDENTITIES = frozenset({"artifact_id", "materialization_id"})


class ArtifactSearch(Closed):
    """One artifact, one saved materialization, or a page of artifacts under filters."""

    artifact_id: UUID | None = Field(
        default=None,
        description="Read this artifact with its head definition and head evidence. Give it alone.",
    )
    materialization_id: UUID | None = Field(
        default=None,
        description="Read this exact saved evidence, such as a citation's. Give it alone.",
    )
    kind: ArtifactKindName | None = Field(
        default=None, description="Return only artifacts of this kind."
    )
    state: Literal["active", "archived"] | None = Field(
        default=None, description="Return only artifacts in this state."
    )
    freshness: DataState | None = Field(
        default=None, description="Return only artifacts whose head evidence is in this state."
    )
    limit: int = Field(
        default=25, ge=1, le=ARTIFACT_PAGE_MAX, description="Artifacts per page, newest first."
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


class StudyDesignSearch(Closed):
    """One page of one part of a study's authored design."""

    experiment_id: UUID = Field(description="The study, as find_experiments or a receipt names it.")
    part: Literal["factors", "design-units", "conditions", "responses"]
    include_retired: bool = Field(
        default=False,
        description="Also return retired factors, design units or responses; conditions "
        "are always the current assignments.",
    )
    limit: int = Field(
        default=50, ge=1, le=PLANNING_LIMITS["read_page"], description="Items per page."
    )
    offset: int = Field(
        default=0, ge=0, le=MAX_OFFSET, description="Items to skip before this page."
    )

    @model_validator(mode="after")
    def _retired_conditions(self) -> StudyDesignSearch:
        """Refuse ``include_retired`` for conditions, whose read has no such filter.

        Raises:
            ValueError: include_retired is true for the conditions part.
        """
        if self.include_retired and self.part == "conditions":
            raise ValueError("include_retired does not apply to conditions")
        return self


DraftKey = Annotated[str, Field(pattern=IDEMPOTENCY_KEY_PATTERN.pattern)]
TemplateKey = Annotated[str, Field(pattern=TEMPLATE_KEY_PATTERN, max_length=TEMPLATE_KEY_MAX)]
MetricCode = Annotated[str, Field(min_length=1, max_length=METRIC_CODE_MAX, pattern=r"^[^,]+$")]

TEMPLATE_KEY_DESCRIPTION = (
    "Starter template key as list_templates reports it, for example `run-comparison:v2`."
)
BINDINGS_DESCRIPTION = (
    "A value for every required slot the template declares in list_templates, and no slot "
    "it does not declare."
)
SPEC_DESCRIPTION = (
    "The artifact definition; `kind` selects timeseries:v1 (a series query overlay), "
    "response_table:v1 (a study matrix page), kpi:v1 (one statistic of one response), "
    "effects:v1 (the Effects outcome of one experiment response), "
    "treatment_comparison:v1 (grouped results a person reviewed in Compare, named by the "
    "fingerprint, catalog and run revisions Compare reported), or "
    "markdown:v1 (a narrative whose citation nodes name materializations)."
)
