"""Exact catalog bindings and suggested corrections for specified-schema uploads."""

import re
from collections import defaultdict
from dataclasses import dataclass

from rapidfuzz.distance import DamerauLevenshtein
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.gas_references import is_setpoint_label
from app.models.domain import MeasurementType
from app.schemas.channel_rules import MetricRule
from app.services.channel_rules import rule_binding_problem
from app.services.csv_reader import BOM
from app.services.gas_flow_check import canonical_unit_problem
from app.services.metric_resolver import TRAILING_HEADER_UNIT
from app.services.unit_conversion import units_share_dimension
from app.services.unit_resolution import UnitResolver, load_unit_resolver


@dataclass(frozen=True)
class ColumnMatch:
    """A rule with a suggestion requires confirmation before the rule can bind."""

    rule: MetricRule | None = None
    suggestion: str | None = None


def _protected_tokens(name: str) -> list[str]:
    # One edit can change O2 to CO2 or the wavelength in an optical density channel.
    return [
        token for token in re.findall(r"[^\W_]+", name) if len(token) <= 3 or not token.isalpha()
    ]


def _nearest(name: str, terms: dict[str, set[MeasurementType]]) -> set[MeasurementType]:
    folded = name.casefold()
    capitalization = {
        metric for term, metrics in terms.items() if term.casefold() == folded for metric in metrics
    }
    if capitalization:
        return capitalization
    candidates: set[MeasurementType] = set()
    best = 3
    for term, metrics in terms.items():
        length = min(len(name), len(term))
        if length < 4:
            continue
        limit = 1 if length < 10 else 2
        distance = DamerauLevenshtein.distance(name, term, score_cutoff=limit)
        if distance > limit or distance > best:
            continue
        if is_setpoint_label(name) != is_setpoint_label(term):
            continue
        if _protected_tokens(name) != _protected_tokens(term):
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


def _match(header: str, terms: dict[str, set[MeasurementType]], units: UnitResolver) -> ColumnMatch:
    header = header.strip().lstrip(BOM).strip()
    suffix = TRAILING_HEADER_UNIT.search(header)
    if suffix is None:
        return ColumnMatch()
    name = header[: suffix.start()].strip()
    symbol = suffix.group().strip()[1:-1].strip()
    if not name or not symbol:
        return ColumnMatch()

    matches = terms.get(name) or _nearest(name, terms)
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
    return [_match(header, terms, units) for header in headers]
