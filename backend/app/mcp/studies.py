"""The study drafting tools: create a planned study, then edit its design part by part.

Every edit names the study revision it was planned against; the adapter sends it as the
study's ``If-Match``, so a person's change in between is a ``412`` and never overwritten.
The API refuses any delegated edit once the study has left ``planned``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from app.kernel.wire import versioned_etag
from app.mcp.client import DESIGN_EDITS, EXPERIMENT_CREATE, ApiResponse, FermplotApi
from app.mcp.drafts import (
    DRAFT_ANNOTATIONS,
    DRAFT_KEY_DESCRIPTION,
    DRAFT_KEY_SCOPE,
    DraftKind,
    Drafts,
)
from app.mcp.journal import DraftCommand
from app.mcp.schemas import DraftKey
from app.mcp.settings import AdapterSettings
from app.schemas.common import Revision
from app.schemas.experiment_design import ConditionBatch, FactorBatch, UnitBatch
from app.schemas.experiment_responses import ResponseBatch
from app.schemas.experiments import ExperimentCreate

EDIT_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
EXPERIMENT_DESCRIPTION = "The study, as create_draft_study or find_experiments reports it."
REVISION_DESCRIPTION = (
    "The study's record_revision this edit was planned against: from the last draft result "
    "for this study, or from find_experiments. A person's change since then refuses the edit."
)
EDIT_RULES = (
    ", all or nothing, under your draft_key. Planned studies only: once a person moves the "
    "study out of planned, every edit is refused. Repeating the same draft_key and arguments "
    "returns the same receipt; a different batch under a used key is refused. Returns the "
    "receipt, the study's new record_revision for the next edit and the human link. Read new "
    "ids back with find_study_design."
)


def _study(api: FermplotApi, settings: AdapterSettings, receipt: dict[str, Any]) -> dict[str, Any]:
    experiment_id = UUID(receipt["result"]["id"])
    return {
        "experiment_id": str(experiment_id),
        "record_revision": receipt["result"]["record_revision"],
        "human_link": settings.study_link(experiment_id),
    }


def _edit_sender(part: str) -> Callable[[FermplotApi, DraftCommand], ApiResponse]:
    def send(api: FermplotApi, entry: DraftCommand) -> ApiResponse:
        experiment_id = UUID(entry.arguments["experiment_id"])
        revision = int(entry.arguments["record_revision"])
        return api.edit_study_design(
            part,
            experiment_id,
            entry.arguments["batch"],
            if_match=versioned_etag("experiment", experiment_id, revision),
            idempotency_key=entry.key,
        )

    return send


def _edit_kind(operation: str, tool: str, part: str) -> DraftKind:
    return DraftKind(operation, tool, (DESIGN_EDITS[part],), _edit_sender(part), _study)


STUDY_CREATE = DraftKind(
    "experiment.create",
    "create_draft_study",
    (EXPERIMENT_CREATE,),
    lambda api, entry: api.create_experiment(entry.arguments["study"], idempotency_key=entry.key),
    _study,
)
FACTOR_EDIT = _edit_kind("experiment.factors.edit", "edit_study_factors", "factors")
UNIT_EDIT = _edit_kind("experiment.units.edit", "edit_study_design_units", "design-units")
CONDITION_EDIT = _edit_kind("experiment.conditions.edit", "edit_study_conditions", "conditions")
RESPONSE_EDIT = _edit_kind("experiment.responses.write", "edit_study_responses", "responses")
STUDY_KINDS = (STUDY_CREATE, FACTOR_EDIT, UNIT_EDIT, CONDITION_EDIT, RESPONSE_EDIT)


def register_study_tools(server: MCPServer, drafts: Drafts) -> None:
    """Add create_draft_study and the four design edit tools to the server, in that order."""

    def _edit(
        kind: DraftKind,
        experiment_id: UUID,
        record_revision: str,
        batch: BaseModel,
        draft_key: str,
    ) -> dict[str, Any]:
        arguments = {
            "experiment_id": str(experiment_id),
            "record_revision": record_revision,
            "batch": batch.model_dump(mode="json", exclude_unset=True),
        }
        return drafts.draft(draft_key, kind, arguments)

    def create_draft_study(
        study: Annotated[
            ExperimentCreate,
            Field(
                description="Name and experiment type, with optional objective, description, "
                "program and predecessor study. Leave owner_membership_id out: the owner is "
                "always the human who minted the credential."
            ),
        ],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        body = study.model_dump(mode="json", exclude_unset=True)
        return drafts.draft(draft_key, STUDY_CREATE, {"study": body})

    def edit_study_factors(
        experiment_id: Annotated[UUID, Field(description=EXPERIMENT_DESCRIPTION)],
        record_revision: Annotated[Revision, Field(description=REVISION_DESCRIPTION)],
        batch: Annotated[
            FactorBatch,
            Field(
                description="`factors`: new factors with name, kind and position (a numeric "
                "factor takes a canonical unit_id or dimensionless true, a categorical one its "
                "levels), patches by id naming only the fields to change, or "
                "{id, retire: true}."
            ),
        ],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return _edit(FACTOR_EDIT, experiment_id, record_revision, batch, draft_key)

    def edit_study_design_units(
        experiment_id: Annotated[UUID, Field(description=EXPERIMENT_DESCRIPTION)],
        record_revision: Annotated[Revision, Field(description=REVISION_DESCRIPTION)],
        batch: Annotated[
            UnitBatch,
            Field(
                description="`units`: new planned units with position and sample_role (and "
                "optional label, design and replicate roles, block, placement and note), "
                "patches by id naming only the fields to change, or {id, retire: true}."
            ),
        ],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return _edit(UNIT_EDIT, experiment_id, record_revision, batch, draft_key)

    def edit_study_conditions(
        experiment_id: Annotated[UUID, Field(description=EXPERIMENT_DESCRIPTION)],
        record_revision: Annotated[Revision, Field(description=REVISION_DESCRIPTION)],
        batch: Annotated[
            ConditionBatch,
            Field(
                description="`assignments`: one planned value per unit and factor, "
                "value_numeric as a decimal string for a numeric factor or value_categorical "
                "as one of a categorical factor's levels; or "
                "{unit_id, factor_id, kind: 'planned', clear: true}."
            ),
        ],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return _edit(CONDITION_EDIT, experiment_id, record_revision, batch, draft_key)

    def edit_study_responses(
        experiment_id: Annotated[UUID, Field(description=EXPERIMENT_DESCRIPTION)],
        record_revision: Annotated[Revision, Field(description=REVISION_DESCRIPTION)],
        batch: Annotated[
            ResponseBatch,
            Field(
                description="`responses`: new responses with label, position and a "
                "scientific spec (and optional objective, target or range and is_primary), "
                "patches by id naming only the fields to change, or {id, retire: true}. "
                "Use schema_version 2 to store a balance definition. "
                "Balance definitions are unavailable for refresh. "
                "Once the batch applies, exactly one active response has is_primary true, so "
                "the first batch names one."
            ),
        ],
        draft_key: Annotated[DraftKey, Field(description=DRAFT_KEY_DESCRIPTION)],
    ) -> dict[str, Any]:
        return _edit(RESPONSE_EDIT, experiment_id, record_revision, batch, draft_key)

    server.add_tool(
        create_draft_study,
        name="create_draft_study",
        title="Create a draft study",
        description=(
            "Create one planned study under your draft_key. " + DRAFT_KEY_SCOPE + " Its owner "
            "is that human, and its receipt names the delegated credential. Repeating the same "
            "draft_key and study returns the same study; a different study under a used key is "
            "refused. Returns the receipt, experiment_id, its first record_revision and the "
            "human link where the scientist reviews the draft and starts it. No tool starts a "
            "study or assigns runs to it."
        ),
        annotations=DRAFT_ANNOTATIONS,
    )
    for tool, title, summary in (
        (edit_study_factors, "Edit study factors", "Add, patch or retire the study's factors"),
        (
            edit_study_design_units,
            "Edit study design units",
            "Add, patch or retire the study's planned units",
        ),
        (
            edit_study_conditions,
            "Edit study conditions",
            "Assign or clear the planned value of each factor for each unit",
        ),
        (
            edit_study_responses,
            "Edit study responses",
            "Add, patch or retire the study's responses and their scientific specs",
        ),
    ):
        server.add_tool(
            tool,
            name=tool.__name__,
            title=title,
            description=summary + EDIT_RULES,
            annotations=EDIT_ANNOTATIONS,
        )
