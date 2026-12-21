"""Exact catalog bindings and suggested corrections for specified-schema uploads."""

import re
from collections import defaultdict
from dataclasses import dataclass

from rapidfuzz.distance import DamerauLevenshtein
from sqlalchemy import ARRAY, String, any_, func, literal, select
from sqlalchemy.orm import Session

from app.core.gas_references import is_setpoint_label
from app.models.domain import MeasurementType, Species
from app.schemas.channel_rules import MetricRule
from app.services.channel_rules import rule_binding_problem
from app.services.csv_reader import BOM
from app.services.gas_flow_check import canonical_unit_problem
from app.services.metric_resolver import TRAILING_HEADER_UNIT
from app.services.unit_conversion import units_share_dimension
from app.services.unit_resolution import UnitResolver, load_unit_resolver

_WORD = re.compile(r"([^\W_]+)")


@dataclass(frozen=True)
class ColumnMatch:
    """A rule with a suggestion requires confirmation before the rule can bind."""

    rule: MetricRule | None = None
    suggestion: str | None = None


def _species_words(
    db: Session, names: list[str], terms: dict[str, set[MeasurementType]]
) -> set[str]:
    if all(name in terms for name in names):
        return set()
    words = {
        word.lower()
        for name in set(names).union(terms)
        for word in _WORD.findall(name)
        if len(word) >= 4
    }
    words.update(
        code
        for metrics in terms.values()
        for metric in metrics
        for code in (metric.species, metric.reported_as)
        if code is not None
    )
    supplied = any_(literal(list(words), ARRAY(String)))
    rows = db.execute(
        select(Species.code, Species.name, Species.alternative_names).where(
            (Species.code == supplied) | (func.lower(Species.name) == supplied)
        )
    )
    return {
        word.lower()
        for code, name, aliases in rows
        for label in (code, name, *aliases)
        for word in _WORD.findall(label)
    }


def _safe_edit(name: str, term: str, distance: int, species: set[str]) -> bool:
    source, target = _WORD.split(name), _WORD.split(term)
    if len(source) != len(target):
        return False
    changes = [(a, b) for a, b in zip(source, target, strict=True) if a != b]
    if len(changes) != 1:
        return False
    original, proposed = changes[0]
    # A substitution can turn ethanal into ethanol even when only ethanol is cataloged.
    if proposed.lower() in species and (distance != 1 or sorted(original) != sorted(proposed)):
        return False
    return (
        original.isalpha()
        and proposed.isalpha()
        and original.lower() not in species
        and min(len(original), len(proposed)) >= (4 if distance == 1 else 10)
    )


def _nearest(
    name: str, terms: dict[str, set[MeasurementType]], species: set[str]
) -> set[MeasurementType]:
    folded = name.casefold()
    capitalization = {
        metric for term, metrics in terms.items() if term.casefold() == folded for metric in metrics
    }
    if capitalization:
        return capitalization
    candidates: set[MeasurementType] = set()
    best = 3
    for term, metrics in terms.items():
        distance = DamerauLevenshtein.distance(name, term, score_cutoff=2)
        if distance > 2 or distance > best:
            continue
        if is_setpoint_label(name) != is_setpoint_label(term):
            continue
        if not _safe_edit(name, term, distance, species):
            continue
        if distance < best:
            candidates.clear()
            best = distance
        candidates.update(metrics)
    return candidates


def _unit_correction(symbol: str) -> str:
    # A generic edit or case fold can change a scale prefix, dimension or gas reference.
    if symbol in {"°c", "ºC", "degc"}:
        return "°C"
    return re.sub(r"/l(?=/|$)", "/L", symbol, count=1)


def _match(
    header: str,
    name: str,
    terms: dict[str, set[MeasurementType]],
    units: UnitResolver,
    species: set[str],
) -> ColumnMatch:
    symbol = header[len(name) :].strip()[1:-1].strip()
    if not name or not symbol:
        return ColumnMatch()

    matches = terms.get(name) or _nearest(name, terms, species)
    if len(matches) != 1:
        return ColumnMatch()
    (metric,) = matches
    stated = units.resolve_stated(symbol)
    corrected = symbol
    unit = stated.unit
    if unit is None and not stated.catalog_rejected:
        corrected = _unit_correction(symbol)
        unit = units.resolve_stated(corrected).unit

    canonical = units.binding_by_id(metric.default_unit_id)
    if (
        unit is None
        or canonical is None
        or not units_share_dimension(unit, canonical)
        or canonical_unit_problem(metric.quantity_kind, canonical) is not None
        or rule_binding_problem(header, metric, unit, units) is not None
    ):
        return ColumnMatch()

    rule = MetricRule(action="metric", metric_id=metric.id, unit_id=unit.id)
    if name in terms and symbol == corrected:
        return ColumnMatch(rule)
    label = metric.name if len(terms[metric.name]) == 1 else metric.code
    return ColumnMatch(rule, f"{label} [{corrected}]")


def match_columns(db: Session, headers: list[str]) -> list[ColumnMatch]:
    """Match each measurement header independently, preserving source order."""
    terms: dict[str, set[MeasurementType]] = defaultdict(set)
    for metric in db.scalars(select(MeasurementType).where(MeasurementType.is_active.is_(True))):
        terms[metric.code].add(metric)
        terms[metric.name].add(metric)
    units = load_unit_resolver(db)
    headers = [header.strip().lstrip(BOM).strip() for header in headers]
    names = [TRAILING_HEADER_UNIT.sub("", header) for header in headers]
    species = _species_words(db, names, terms)
    return [
        _match(header, name, terms, units, species)
        for header, name in zip(headers, names, strict=True)
    ]
