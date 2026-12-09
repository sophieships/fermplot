"""The public profile library: approved layouts kept as data, resolved against this catalogue."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import UTF8_COMPACT, canonical_digest
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import MeasurementType, Unit
from app.schemas.channel_rules import IgnoreRule, MetricRule
from app.schemas.profile_library import (
    ENTRY_ID_PATTERN,
    CatalogueRule,
    LibraryEntry,
    LibraryEntryRead,
    LibraryProfile,
)
from app.services.channel_rules import pin_rules, rule_binding_problem
from app.services.gas_flow_check import GasProblem
from app.services.unit_conversion import units_share_dimension
from app.services.unit_resolution import UnitResolver, load_unit_resolver

LIBRARY_ROOT = Path(__file__).resolve().parents[1] / "profile_library"
RULES_UNRESOLVED = "library_rules_unresolved"


@dataclass(frozen=True)
class Entry:
    """One library entry: its id, what it is, and the profile it proposes."""

    id: str
    entry: LibraryEntry
    profile: LibraryProfile
    directory: Path

    def summary(self) -> LibraryEntryRead:
        """Return the entry as the library lists it."""
        return LibraryEntryRead(
            id=self.id,
            software=self.entry.software,
            version=self.entry.version,
            container=self.profile.layout.container.kind,
            target=self.profile.layout.target,
            channel_count=len(self.profile.channels),
        )

    def digest(self) -> str:
        """Return the digest of the profile the entry proposes, as the repository holds it."""
        return canonical_digest(self.profile.model_dump(mode="json"), UTF8_COMPACT)


@cache
def load_library(root: Path) -> dict[str, Entry]:
    """Read every entry directory under ``root``, by id.

    Raises:
        ValueError: a directory's name is not an entry id.
        pydantic.ValidationError: an entry's ``entry.json`` or ``profile.json`` is malformed.
    """
    found: dict[str, Entry] = {}
    for directory in sorted(path for path in root.iterdir() if path.is_dir()):
        if re.fullmatch(ENTRY_ID_PATTERN, directory.name) is None:
            raise ValueError(f"{directory.name!r} is not a profile library entry id")
        found[directory.name] = Entry(
            id=directory.name,
            entry=LibraryEntry.model_validate_json((directory / "entry.json").read_bytes()),
            profile=LibraryProfile.model_validate_json((directory / "profile.json").read_bytes()),
            directory=directory,
        )
    return found


def entries() -> list[Entry]:
    """Return the library's entries, by id."""
    return list(load_library(LIBRARY_ROOT).values())


def entry(entry_id: str) -> Entry:
    """Return one entry.

    Raises:
        NotVisible: the library holds no entry with this id.
    """
    found = load_library(LIBRARY_ROOT).get(entry_id)
    if found is None:
        raise NotVisible
    return found


def _accepts(resolver: UnitResolver, metric: MeasurementType, unit: Unit) -> bool:
    canonical = resolver.canonical_unit(metric)
    return canonical is None or units_share_dimension(unit, canonical)


def _problems(
    resolver: UnitResolver,
    channel: str,
    rule: CatalogueRule,
    metric: MeasurementType | None,
    unit: Unit | None,
) -> list[dict[str, str]]:
    problems = []
    binding_problem = (
        rule_binding_problem(channel, metric, unit, resolver) if metric is not None else None
    )
    if metric is None:
        problems.append({"field": "metric", "value": rule.metric, "reason": "unknown"})
    elif binding_problem == GasProblem.SETPOINT_NEEDS_SETPOINT_METRIC:
        problems.append({"field": "metric", "value": rule.metric, "reason": binding_problem.value})
    if rule.unit is None:
        return problems
    if unit is None:
        problems.append({"field": "unit", "value": rule.unit, "reason": "unknown"})
    elif binding_problem == GasProblem.CHOSEN_UNIT_NOT_MOLAR_FLOW:
        problems.append({"field": "unit", "value": rule.unit, "reason": binding_problem.value})
    elif metric is not None and not _accepts(resolver, metric, unit):
        problems.append({"field": "unit", "value": rule.unit, "reason": "incompatible"})
    return problems


def resolve_rules(db: Session, found: Entry) -> dict[str, MetricRule | IgnoreRule]:
    """Resolve the entry's rules to this catalogue's metrics and units, pinned as they stand.

    Raises:
        Refusal: ``422 library_rules_unresolved`` with ``rules``, one entry per problem
            sorted by channel, naming its ``channel``, ``field`` (``metric`` or ``unit``),
            the ``value`` the entry names and the ``reason``: ``unknown`` for a metric code
            that is not active or a unit symbol the catalogue does not hold,
            ``incompatible`` for a unit that does not share the metric's dimension, or the
            code for an invalid gas-flow metric or unit choice.
    """
    return resolve_catalogue_rules(db, found.profile.channels)


def resolve_catalogue_rules(
    db: Session, channels: Mapping[str, CatalogueRule | IgnoreRule]
) -> dict[str, MetricRule | IgnoreRule]:
    """Resolve portable channel rules to pinned metric and unit identities."""
    if not channels:
        return {}
    resolver = load_unit_resolver(db)
    codes = {rule.metric for rule in channels.values() if isinstance(rule, CatalogueRule)}
    metrics = {
        metric.code: metric
        for metric in db.scalars(
            select(MeasurementType).where(
                MeasurementType.code.in_(codes), MeasurementType.is_active.is_(True)
            )
        )
    }
    rules: dict[str, MetricRule | IgnoreRule] = {}
    unresolved: list[dict[str, str]] = []
    for channel, rule in sorted(channels.items()):
        if isinstance(rule, IgnoreRule):
            rules[channel] = rule
            continue
        metric, unit = metrics.get(rule.metric), resolver.resolve(rule.unit).unit
        problems = _problems(resolver, channel, rule, metric, unit)
        unresolved.extend({"channel": channel, **problem} for problem in problems)
        if metric is not None and not problems:
            rules[channel] = MetricRule(
                action="metric", metric_id=metric.id, unit_id=None if unit is None else unit.id
            )
    if unresolved:
        raise Refusal(RefusalKind.INVALID, RULES_UNRESOLVED, rules=unresolved)
    return pin_rules(db, rules)
