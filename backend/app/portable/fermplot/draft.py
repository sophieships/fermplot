"""A portable review draft contains native questions and citations, never computed answers."""

import json
from pathlib import Path
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

DRAFT_BYTES = 256 * 1024
Revision = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)$")]
Text = Annotated[str, Field(min_length=1, max_length=2000)]


def read_bytes(path: str | Path, limit: int) -> bytes:
    with Path(path).open("rb") as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path} exceeds {limit} bytes")
    return data


def _distinct(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate draft field {key}")
        fields[key] = value
    return fields


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Source(Closed):
    kind: Literal["current"]
    experiment_id: UUID
    record_revision: Revision
    context_revision: Revision
    completion_snapshot_id: None = None


class ReplicateDeclaration(Closed):
    kind: Literal["grouped", "independent", "unspecified", "unplanned"]
    group: Text | None


class RunPin(Closed):
    declaration: ReplicateDeclaration | None = None
    run_id: UUID
    data_revision: Revision
    analysis_run_id: UUID | None
    analysis_result_id: UUID | None
    input_manifest_id: UUID | None


class Selection(Closed):
    factor_version_ids: list[UUID] = Field(default_factory=list, max_length=20)
    source: Source
    condition_kind: Literal["planned"]
    response_id: UUID
    spec_version_id: UUID
    catalogue_epoch: Revision
    active_plan_id: UUID | None
    active_plan_digest: str | None
    runs: list[RunPin] = Field(min_length=1, max_length=200)

    def requests(self) -> dict[str, dict[str, JsonValue]]:
        return comparison_requests(self.source.experiment_id, self.response_id)


def comparison_requests(experiment_id: UUID, response_id: UUID) -> dict[str, dict[str, JsonValue]]:
    experiment = str(experiment_id)
    response = str(response_id)
    return {
        "means": {
            "spec": {
                "kind": "kpi:v1",
                "title": "Mean per run by treatment",
                "statistic": "mean",
                "by_treatment": True,
                "query": {
                    "kind": "table",
                    "experiment_id": experiment,
                    "response_ids": [response],
                },
                "response_id": response,
            }
        },
        "effects": {
            "spec": {
                "kind": "effects:v1",
                "title": "Effects by independent unit",
                "experiment_id": experiment,
                "response_id": response,
            }
        },
    }


class MeanCitation(Closed):
    request: Literal["means"]
    field: Literal["value", "eligible_count"]
    levels: list[Text] = Field(min_length=1, max_length=20)


class EffectsCitation(Closed):
    request: Literal["effects"]
    field: Literal["estimate", "units", "low", "high"]
    levels: list[Text] = Field(min_length=1, max_length=20)


Paragraph = Text | Annotated[MeanCitation | EffectsCitation, Field(discriminator="request")]


class DraftScopeError(ValueError):
    """A fixed explanation safe to show without disclosing draft content."""


class Draft(Closed):
    """One whole-study comparison. The server resolves the current plan and cited levels."""

    schema_version: Literal[1]
    question: Text
    intent: Literal["planned", "exploratory"]
    selection: Selection
    requests: dict[str, dict[str, JsonValue]]
    narrative: list[Paragraph] = Field(max_length=64)

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if len({p.run_id for p in self.selection.runs}) != len(self.selection.runs):
            raise DraftScopeError(
                "Duplicate run in selection. Export the full current matrix again."
            )
        versions = self.selection.factor_version_ids
        if len(set(versions)) != len(versions):
            raise DraftScopeError("Duplicate factor version in selection.")
        for item in self.narrative:
            if not isinstance(item, str) and len(item.levels) != len(versions):
                raise DraftScopeError("Cite one level per pinned categorical factor version.")
        if self.intent == "planned" and (
            self.selection.active_plan_id is None or not bool(self.selection.active_plan_digest)
        ):
            raise DraftScopeError("Planned intent requires an active analysis plan.")
        means = self.requests.get("means", {}).get("spec")
        if (
            self.requests != self.selection.requests()
            or not isinstance(means, dict)
            or means.get("by_treatment") is not True
        ):
            raise DraftScopeError(
                "Rebuild requests with study.compare(). Supply neither answers nor run subsets."
            )
        return self

    @classmethod
    def read(cls, path: str | Path) -> Self:
        return cls.parse_bytes(read_bytes(path, DRAFT_BYTES))

    @classmethod
    def parse_bytes(cls, data: bytes) -> Self:
        if len(data) > DRAFT_BYTES:
            raise ValueError("Review draft exceeds 256 KiB.")
        # JSON decoders otherwise keep only the last of two requests with the same key.
        json.loads(data, object_pairs_hook=_distinct)
        return cls.model_validate_json(data)

    def write(self, path: str | Path) -> None:
        data = self.model_dump_json().encode()
        if len(data) > DRAFT_BYTES:
            raise ValueError("Review draft exceeds 256 KiB. Shorten the narrative.")
        self.model_validate_json(data)
        Path(path).write_bytes(data)
