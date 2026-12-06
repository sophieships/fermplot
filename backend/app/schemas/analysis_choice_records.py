"""Choice values and their origins in analysis responses."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field, JsonValue, StrictStr, TypeAdapter

from app.core.analysis_choice_types import ChoiceLevel, FactName
from app.core.analysis_choices import ANALYSIS_CHOICES
from app.schemas.choice_coverage import NotAChoice
from app.schemas.common import ClosedStrict


def _registered_choice_key(key: str) -> str:
    if key not in ANALYSIS_CHOICES:
        raise ValueError(f"Unknown analysis choice: {key}")
    return key


RegisteredChoiceKey = Annotated[StrictStr, AfterValidator(_registered_choice_key)]


class ChoiceFact(ClosedStrict):
    """A fact read by a default rule."""

    name: FactName
    value: JsonValue


class GuaranteeOrigin(ClosedStrict):
    """An invariant the calculation follows."""

    kind: Literal["guarantee"]


class DefaultOrigin(ClosedStrict):
    """A default rule and the evidence available for it."""

    kind: Literal["default"]
    rule_id: str
    rule_version: int
    facts: list[ChoiceFact]


class ConventionOrigin(ClosedStrict):
    """The organization convention version that supplied the value."""

    kind: Literal["convention"]
    version: int


class PersonOrigin(ClosedStrict):
    """The person who set the value and where and when they did so."""

    kind: Literal["person"]
    actor: str
    principal_id: UUID
    time: datetime
    level: ChoiceLevel
    analysis_plan_revision: Annotated[
        int | None, NotAChoice("Identifies the revision that supplied the choice.")
    ] = Field(default=None, exclude_if=lambda value: value is None)


class ChoiceRecord(ClosedStrict):
    """An effective choice and where it came from."""

    key: RegisteredChoiceKey
    value: JsonValue
    origin: Annotated[
        GuaranteeOrigin | DefaultOrigin | ConventionOrigin | PersonOrigin,
        Field(discriminator="kind"),
    ]
    non_default: bool


CHOICE_RECORDS = TypeAdapter(list[ChoiceRecord])
