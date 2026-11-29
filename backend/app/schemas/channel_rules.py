"""Channel rules: the metric and unit one exact channel name is, or why it is ignored."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from app.models.domain import ChannelIgnoreReason
from app.schemas.common import Closed, Digest, ResponseModel

CHANNEL_RULES_MAX = 1024
CHANNEL_NAME_CHARS = 255


class MetricRule(Closed, ResponseModel):
    """The channel is this metric in this unit, pinned to the catalogue entries reviewed.

    ``metric_fingerprint`` is the metric's row as stored and ``unit_fingerprint`` the
    unit's conversion tree. A request may leave either out, and the server pins it to the
    catalogue as it stands; a revision's rule carries both.
    """

    action: Literal["metric"]
    metric_id: UUID
    unit_id: UUID
    metric_fingerprint: Digest | None = None
    unit_fingerprint: Digest | None = None


class IgnoreRule(Closed):
    """The channel is not wanted: it keeps its raw rows and normalises to nothing."""

    action: Literal["ignore"]
    reason: ChannelIgnoreReason


ChannelRule = Annotated[MetricRule | IgnoreRule, Field(discriminator="action")]
ChannelName = Annotated[str, StringConstraints(min_length=1, max_length=CHANNEL_NAME_CHARS)]
ChannelRules = Annotated[dict[ChannelName, ChannelRule], Field(max_length=CHANNEL_RULES_MAX)]


class ChannelRulesApply(Closed):
    """The newer approved revision of the source's profile whose channel rules it applies."""

    source_profile_revision_id: UUID
