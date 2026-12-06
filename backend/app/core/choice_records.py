"""Build analysis choice records from registered rules and stamped origins."""

from collections.abc import Mapping
from datetime import datetime
from uuid import UUID

from pydantic import JsonValue

from app.core.analysis_choice_types import ChoiceEffect, ChoiceLevel, FactName
from app.core.analysis_choices import ANALYSIS_CHOICES, ChoiceKey
from app.schemas.analysis_choice_records import (
    ChoiceFact,
    ChoiceRecord,
    ConventionOrigin,
    DefaultOrigin,
    GuaranteeOrigin,
    PersonOrigin,
)

type RecordedOrigin = ConventionOrigin | DefaultOrigin | GuaranteeOrigin | PersonOrigin
type EffectiveChoice = tuple[JsonValue, RecordedOrigin | None]


def person_origin(
    actor: str, principal_id: UUID, time: datetime, level: ChoiceLevel
) -> PersonOrigin:
    """Attribute a choice to the author of its recorded change."""
    return PersonOrigin(
        kind="person", actor=actor, principal_id=principal_id, time=time, level=level
    )


def choice_record(
    key: ChoiceKey,
    value: JsonValue,
    recorded_origin: RecordedOrigin | None = None,
    *,
    facts: Mapping[FactName, JsonValue] | None = None,
) -> ChoiceRecord:
    """Use the stamped origin, or the register's rule and available facts."""
    rule = ANALYSIS_CHOICES[key].rule
    origin = recorded_origin
    if origin is None:
        origin = (
            DefaultOrigin(
                kind="default",
                rule_id=rule.id,
                rule_version=rule.version,
                facts=[
                    ChoiceFact(name=name, value=facts[name])
                    for name in rule.facts
                    if facts is not None and name in facts
                ],
            )
            if rule is not None
            else GuaranteeOrigin(kind="guarantee")
        )
    return ChoiceRecord(
        key=key,
        value=value,
        origin=origin,
        non_default=rule is not None and isinstance(origin, PersonOrigin),
    )


def effect_choices(
    effect: ChoiceEffect,
    effective: Mapping[ChoiceKey, EffectiveChoice | None],
    facts: Mapping[FactName, JsonValue],
) -> list[ChoiceRecord]:
    """Record an effect's registered rules and settings with available evidence."""
    choices = []
    for key, entry in ANALYSIS_CHOICES.items():
        if effect not in entry.affects or entry.kind == "declaration":
            continue
        rule = entry.rule
        choice = effective.get(key, (rule.reason if rule is not None else True, None))
        if choice is not None:
            choices.append(choice_record(key, *choice, facts=facts))
    return choices
