"""Wire models for run fact declarations and their evidence."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field

from app.schemas.audit import ChangeReasonPayload
from app.schemas.choice_coverage import choice_bearing
from app.schemas.common import Closed, Digest, FiniteNumber

CatalogCode = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]


class RunFactCodeRead(Closed):
    """A code and its display information from a global run fact catalog."""

    model_config = ConfigDict(from_attributes=True)

    code: str
    label: str
    position: int
    aliases: list[str]
    retired_at: datetime | None


class EventSource(Closed):
    filename: str
    sheet: str | None
    row: int
    sha256: Digest
    multiple: bool
    hours: float | None
    edited: bool = False


class PersonOrigin(Closed):
    """A value chosen by an authenticated person."""

    kind: Literal["person"]
    actor: str
    principal_id: UUID
    at: datetime


class EventKindRuleOrigin(Closed):
    """The rule, version, and source label used to classify an event."""

    kind: Literal["default_rule"]
    rule_id: str
    version: int
    source_label: str


class OperationModeSourceOrigin(Closed):
    """The source that declared a run's operating mode."""

    kind: Literal["source"]
    source: str
    source_label: str


EventKindOrigin = Annotated[PersonOrigin | EventKindRuleOrigin, Field(discriminator="kind")]
OperationModeOrigin = Annotated[
    PersonOrigin | OperationModeSourceOrigin, Field(discriminator="kind")
]


class TimeTrigger(Closed):
    """An event triggered at its recorded time."""

    kind: Literal["time"]


class CriterionTrigger(Closed):
    """An event triggered when a metric met a threshold."""

    kind: Literal["criterion"]
    metric: Annotated[str, Field(min_length=1, pattern=r"\S")]
    operator: Literal["<", ">", "<=", ">="]
    value: FiniteNumber


EventTrigger = Annotated[TimeTrigger | CriterionTrigger, Field(discriminator="kind")]


@choice_bearing()
class RunEventUpdate(ChangeReasonPayload, Closed):
    """Replace the event's kind and optional trigger as one declaration."""

    event_kind: CatalogCode
    trigger: EventTrigger | None = None


@choice_bearing()
class RunOperationModeUpdate(ChangeReasonPayload, Closed):
    """Declare or clear the run's operation mode."""

    operation_mode: CatalogCode | None
