"""Choice records for the versioned Effects read."""

from collections.abc import Mapping

from pydantic import JsonValue

from app.core.analysis_choice_types import ChoiceKey, FactName
from app.core.analysis_choices import ANALYSIS_CHOICES
from app.schemas.analysis_choice_records import (
    ChoiceFact,
    ChoiceRecord,
    ConventionOrigin,
    DefaultOrigin,
    GuaranteeOrigin,
    PersonOrigin,
)

type EffectiveChoice = tuple[JsonValue, ConventionOrigin | PersonOrigin | None]


def effects_choices(
    effective: Mapping[ChoiceKey, EffectiveChoice | None],
    facts: Mapping[FactName, JsonValue],
) -> list[ChoiceRecord]:
    """Record the Effects rules and settings whose values and origins are available."""
    choices = []
    for key, entry in ANALYSIS_CHOICES.items():
        if "effects_read" not in entry.affects or entry.kind == "declaration":
            continue
        rule = entry.rule
        choice = effective.get(key, (rule.reason if rule is not None else True, None))
        if choice is None:
            continue
        value, recorded_origin = choice
        origin: ConventionOrigin | DefaultOrigin | GuaranteeOrigin | PersonOrigin
        if recorded_origin is not None:
            origin = recorded_origin
        elif rule is not None:
            origin = DefaultOrigin(
                kind="default",
                rule_id=rule.id,
                rule_version=rule.version,
                facts=[
                    ChoiceFact(name=name, value=facts[name]) for name in rule.facts if name in facts
                ],
            )
        else:
            origin = GuaranteeOrigin(kind="guarantee")
        choices.append(
            ChoiceRecord(
                key=key, value=value, origin=origin, non_default=isinstance(origin, PersonOrigin)
            )
        )
    return choices
