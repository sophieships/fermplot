"""Channel rules: the metric and unit one exact channel name is, or why it is ignored."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.models.domain import ChannelIgnoreReason
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import Closed, Digest, ResponseModel

CHANNEL_RULES_MAX = 1024
CHANNEL_NAME_CHARS = 255


class MetricRule(Closed, ResponseModel):
    """The channel is this metric in this unit, pinned to the catalogue entries reviewed.

    ``metric_fingerprint`` is the metric's row as stored and ``unit_fingerprint`` the
    unit's conversion tree. A request may leave either out, and the server pins it to the
    catalogue as it stands; a revision's rule carries both. A rule with no ``unit_id``
    binds the metric only: the channel takes the unit its header states, as a channel of
    that metric with no rule does, and an unresolved unit waits at unit review.
    """

    action: Annotated[Literal["metric"], NotAChoice("Identifies a channel binding rule.")]
    metric_id: Annotated[UUID, NotAChoice("Identifies the metric measured by the source.")]
    unit_id: Annotated[UUID | None, NotAChoice("Identifies the unit used by the source.")] = None
    metric_fingerprint: Annotated[
        Digest | None, NotAChoice("Identifies the reviewed metric revision.")
    ] = None
    unit_fingerprint: Annotated[
        Digest | None, NotAChoice("Identifies the reviewed conversion tree.")
    ] = None

    @model_validator(mode="after")
    def _unit_fingerprint_pins_a_unit(self) -> "MetricRule":
        if self.unit_id is None and self.unit_fingerprint is not None:
            raise ValueError("unit_fingerprint pins a unit_id the rule does not name")
        return self


class IgnoreRule(Closed):
    """The channel is not wanted: the upload stays retained and no channel rows are stored."""

    action: Annotated[Literal["ignore"], NotAChoice("Identifies a channel exclusion rule.")]
    reason: Annotated[ChannelIgnoreReason, NotAChoice("Records why ingestion ignores the channel.")]


ChannelRule = Annotated[MetricRule | IgnoreRule, Field(discriminator="action")]
ChannelName = Annotated[str, StringConstraints(min_length=1, max_length=CHANNEL_NAME_CHARS)]
ChannelRules = Annotated[dict[ChannelName, ChannelRule], Field(max_length=CHANNEL_RULES_MAX)]


class StaleChannelRule(Closed):
    """A channel rule whose metric or unit pin has changed."""

    channel: ChannelName
    metric_id: UUID
    unit_id: UUID | None
    stale: list[Literal["metric", "unit"]]


class ChannelRulesApply(Closed):
    """The newer approved revision of the source's profile whose channel rules it applies."""

    source_profile_revision_id: UUID
