"""Choice values and their origins in analysis responses."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field, JsonValue, StrictStr, TypeAdapter

from app.core.analysis_choice_types import ChoiceLevel, FactName
from app.core.analysis_choices import ANALYSIS_CHOICES
from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import ClosedStrict


def _registered_choice_key(key: str) -> str:
    if key not in ANALYSIS_CHOICES:
        raise ValueError(f"Unknown analysis choice: {key}")
    return key


RegisteredChoiceKey = Annotated[StrictStr, AfterValidator(_registered_choice_key)]
_EVIDENCE = NotAChoice("Reports recorded choice evidence.")


class ChoiceFact(ClosedStrict):
    """A fact read by a default rule."""

    name: Annotated[FactName, _EVIDENCE]
    value: Annotated[JsonValue, _EVIDENCE]


class GuaranteeOrigin(ClosedStrict):
    """An invariant the calculation follows."""

    kind: Annotated[Literal["guarantee"], _EVIDENCE]


class DefaultOrigin(ClosedStrict):
    """A default rule and the evidence available for it."""

    kind: Annotated[Literal["default"], _EVIDENCE]
    rule_id: Annotated[str, _EVIDENCE]
    rule_version: Annotated[int, _EVIDENCE]
    facts: list[ChoiceFact]


class ConventionOrigin(ClosedStrict):
    """The organization convention version that supplied the value."""

    kind: Annotated[Literal["convention"], _EVIDENCE]
    version: Annotated[int, _EVIDENCE]


class PersonOrigin(ClosedStrict):
    """The person who set the value and where and when they did so."""

    kind: Annotated[Literal["person"], _EVIDENCE]
    actor: Annotated[str, _EVIDENCE]
    principal_id: Annotated[UUID, _EVIDENCE]
    time: Annotated[datetime, _EVIDENCE]
    level: Annotated[ChoiceLevel, _EVIDENCE]
    analysis_plan_revision: Annotated[
        int | None, NotAChoice("Identifies the revision that supplied the choice.")
    ] = Field(default=None, exclude_if=lambda value: value is None)


@choice_bearing()
class ChoiceRecord(ClosedStrict):
    """An effective choice and where it came from."""

    key: Annotated[RegisteredChoiceKey, _EVIDENCE]
    value: Annotated[JsonValue, _EVIDENCE]
    origin: Annotated[
        GuaranteeOrigin | DefaultOrigin | ConventionOrigin | PersonOrigin,
        Field(discriminator="kind"),
    ]
    non_default: Annotated[bool, _EVIDENCE]


CHOICE_RECORDS = TypeAdapter(list[ChoiceRecord])
