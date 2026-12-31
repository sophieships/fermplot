"""Resolve a channel against active catalogue terms and the unit it reports."""

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.feed_rates import FEED_RATES
from app.core.gas_references import excluded_quantity_kinds, is_gas_volume_rate
from app.core.layout_profile import trailing_unit
from app.core.quantity_kinds import CUMULATIVE_KINDS, GAS_FLOW_KINDS
from app.core.record_producers import COMMA_UNIT, TRAILING_HEADER_UNIT
from app.models.domain import MeasurementType, Species, Unit
from app.services.unit_conversion import units_share_dimension
from app.services.unit_resolution import UnitResolver, load_unit_resolver

# Seeding never replaces a lab's existing catalogue rows. Index export spellings
# with their active metric so installed and freshly seeded catalogues agree.
_EXPORT_TERMS: dict[str, tuple[str, ...]] = {
    "ph": ("pH-Wert", "pH値", "OPC_pH"),
    "do": (
        "Gelöster Sauerstoff",
        "Oxygène dissous",
        "Oxígeno disuelto",
        "溶存酸素飽和率",
        "O2 Saturation",
        "OPC_DO2",
    ),
    "temperature": (
        "Temperatur",
        "Température",
        "Temperatura",
        "温度",
        "Vessel Temperature",
        "OPC_Temperature",
        "media_temp",
    ),
    "agitation": (
        "Stir speed",
        "Rührerdrehzahl",
        "Vitesse d’agitation",
        "Velocidad de agitación",
        "撹拌速度",
        "OPC_AgitatorSpeed",
    ),
    "glucose": ("Gluc", "Glukose", "Glucosa", "グルコース"),
    "vessel_volume": ("Liquid volume", "Reactor volume"),
    "total_cell_density": ("Total Cell Conc.", "TCD Mean", "Total"),
    "dead_cell_density": ("Dead Cell Conc.", "Dead"),
    "viable_cell_density": (
        "Viable Density",
        "Viable Cell Conc.",
        "Live cell concentration",
        "VCD Mean",
        "Densité de cellules viables",
        "Densidad de células viables",
        "Lebendzelldichte",
        "生細胞密度",
        "Live",
        "Viable cells",
        "Live Cell Count",
    ),
    "viability_percent": ("Viability Mean", "Viabilité", "Viabilidad", "Zellviabilität", "生存率"),
    "lactate_conc": ("Lac", "Laktat", "Lactato", "乳酸"),
    "osmolality": ("Osm",),
    "cell_diameter": (
        "Average diameter",
        "Estimated cell diameter",
        "Avg Diameter",
        "Avg. diameter Mean",
    ),
    "dry_cell_weight": ("CDW",),
    "o2_percent": ("O2%", "OPC_O2_offgas"),
    "co2_percent": ("CO2%", "OPC_CO2_offgas"),
    "inlet_o2_percent": ("O2 fraction inlet",),
    "inlet_co2_percent": ("CO2 fraction inlet",),
    "ammonia_conc": ("NH4+",),
}
_SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
_ROLES = (
    r"out|output|cv|control(?:ler)?|actuator",
    r"mode|state|status",
    r"minimum|maximum",
    r"sd|std|stdev|stddev|standard deviation|sem|variance|stderr|σ",
    r"raw|signal|rfu|na|mv",
    r"setpoint|set point|sp|sollwert|consigne|target",
)
_GASES = {"oxygen": "o2", "do": "o2", "do2": "o2", "carbon dioxide": "co2"}
_CELL_NAMES = {"live", "viable cells", "live cell count", "total", "dead"}
_CELL_DENSITY = re.compile(r"(?:cells?|10\^6)\s*/\s*[mμµ]?l\b", re.I)


def _terms(metric: MeasurementType) -> tuple[str, ...]:
    return (
        metric.code,
        metric.name,
        *(metric.alternative_names or []),
        *_EXPORT_TERMS.get(metric.code, ()),
    )


def _fold(text: str) -> str:
    return " ".join(text.translate(_SUBSCRIPTS).casefold().split())


def _name(header: str) -> str:
    base = TRAILING_HEADER_UNIT.sub("", COMMA_UNIT.sub("", header))
    return _fold(re.sub(r"^\d+ - ", "", base))


def _words(label: str) -> str:
    return re.sub(r"[\W_]+", " ", _fold(label)).strip()


def _gases(words: str) -> set[str]:
    return {
        _GASES.get(gas, gas)
        for gas in re.findall(r"\b(?:do2?|oxygen|o2|co2|n2|h2o|carbon dioxide)\b", words)
    }


def _conflicts(label: str, metric: MeasurementType, symbol: str) -> bool:
    words = _words(label)
    target = _words(f"{metric.code} {metric.name} {metric.species or ''}")
    if any(
        bool(re.search(rf"\b({role})\b", words)) != bool(re.search(rf"\b({role})\b", target))
        for role in _ROLES
    ):
        return True
    if (
        "au" in words.split()
        and "od" not in target.split()
        and "optical density" not in target
        and "au ml" not in words
    ):
        return True
    if _gases(words) - _gases(target):
        return True
    kind = metric.quantity_kind or ""
    if "diameter" in target and "viable" in words and "viable" not in target:
        return True
    if "gas_fraction" in kind and re.search(r"\b(?:dissolved|sat|saturation|do|do2|flow)\b", words):
        return True
    if "inlet" in kind and re.search(r"\b(?:off ?gas|exhaust|outlet)\b", words):
        return True
    if "outlet" in kind and re.search(r"\b(?:inlet|sparging)\b", words):
        return True
    if "dissolved" in target and re.search(r"\b(?:off ?gas|exhaust|inlet|outlet|vol|v v)\b", words):
        return True
    if (kind in GAS_FLOW_KINDS or kind in FEED_RATES) and re.search(
        r"\b(?:total volume|cumulative|delivered)\b", words
    ):
        return True
    if "count" in target.split() and (_CELL_DENSITY.search(symbol) or "density" in words):
        return True
    if (kind == "volume" or kind in CUMULATIVE_KINDS) and re.search(r"\b(?:flow|rate)\b", words):
        return True
    if (
        "count" not in target
        and re.search(r"\b(?:counts?|viable cells|live cells)\b", words)
        and not _CELL_DENSITY.search(symbol)
    ):
        return True
    if metric.code == "ammonia_conc" and "nh4" in words and metric.reported_as != "ammonium":
        return True
    wavelengths = re.findall(r"(\d+)\s*nm\b", words)
    return bool(wavelengths and "600" in target and set(wavelengths) != {"600"})


@dataclass
class ResolveResult:
    """A candidate without a metric is a question, even if it is the only candidate."""

    metric: MeasurementType | None = None
    confidence: float = 0.0
    candidates: list[tuple[MeasurementType, float]] = field(default_factory=list)


class MetricResolver:
    """Resolve unique catalogue terms. Similarity orders suggestions for review."""

    def __init__(self, db: Session, units: UnitResolver | None = None) -> None:
        self._units = units or load_unit_resolver(db)
        self._metrics = db.query(MeasurementType).filter(MeasurementType.is_active.is_(True)).all()
        self._exact: dict[str, set[MeasurementType]] = {}
        self._dimensions: dict[str, Unit] = {}
        self._hints: dict[str, Unit] = {}
        # A lab may measure lactose without having a maltose metric.
        self._species = {code for code in db.scalars(select(Species.code)) if code.isalpha()}
        for metric in self._metrics:
            for term in _terms(metric):
                key = _fold(term)
                self._exact.setdefault(key, set()).add(metric)
                suffix = trailing_unit(term)
                if suffix is None:
                    continue
                if (unit := self._units.resolve(suffix).unit) is not None:
                    self._exact.setdefault(_name(term), set()).add(metric)
                    self._hints.setdefault(metric.code, unit)
                elif is_gas_volume_rate(suffix):
                    self._exact.setdefault(_name(term), set()).add(metric)
            if (unit := self._units.binding_by_id(metric.default_unit_id)) is not None:
                self._dimensions[metric.code] = unit

    def _compatible(self, metric: MeasurementType, symbol: str) -> bool:
        if not symbol:
            return True
        if is_gas_volume_rate(symbol) and metric.quantity_kind in GAS_FLOW_KINDS:
            return True
        canonical = self._dimensions.get(metric.code) or self._hints.get(metric.code)
        stated = self._units.resolve_stated(symbol).unit
        if stated is not None and metric.quantity_kind in GAS_FLOW_KINDS:
            return self._units.is_gas_unit(stated.id)
        if stated is not None and canonical is not None:
            return units_share_dimension(stated, canonical)
        if is_gas_volume_rate(symbol):
            return metric.quantity_kind == "vessel_volume_feed_rate"
        if symbol.casefold() in {"mv", "na", "rfu", "au", "cells", "count", "counts"}:
            return symbol == "AU" and (
                metric.quantity_kind == "optical_density" or "od" in _words(metric.code).split()
            )
        return True

    def resolve(
        self, column_name: str, unit_symbol: str | None = None, *, source_header: str | None = None
    ) -> ResolveResult:
        """Resolve a source label with any separate unit cell and long-table value header."""
        name = _name(column_name)
        comma = COMMA_UNIT.search(column_name)
        inline = comma[1].strip() if comma else trailing_unit(column_name.strip())
        symbol = unit_symbol or inline or ""
        value_unit = trailing_unit(source_header) if source_header is not None else None
        label = f"{column_name} {source_header or ''} {symbol}"
        matches = self._exact.get(name, set()) | self._exact.get(_fold(column_name), set())
        score = 100.0
        if not matches and len(name) <= 255:
            # A repeated keystroke keeps the same letters in order. A substitution
            # or deletion could turn ethanal into ethanol or CO2 into O2.
            for duplicate in re.finditer(r"([a-z])\1", name):
                term = name[: duplicate.start()] + name[duplicate.start() + 1 :]
                if len(term) >= 5:
                    matches.update(
                        m
                        for m in self._exact.get(term, ())
                        if m.quantity_kind not in CUMULATIVE_KINDS
                    )
                    score = fuzz.ratio(name, term)
        allowed = sorted(matches, key=lambda m: m.code)
        candidates = [(metric, score) for metric in allowed]
        if not candidates:
            return ResolveResult(candidates=self._suggest(name, symbol))
        if len(allowed) == 1:
            metric = allowed[0]
            species = set(_words(label).split()) & self._species
            if (
                not _conflicts(label, metric, symbol)
                and (metric.species is None or not species - {metric.species, metric.reported_as})
                and (
                    not metric.code.endswith("cell_density")
                    or name not in _CELL_NAMES
                    or _CELL_DENSITY.search(symbol)
                )
                and self._compatible(metric, symbol)
                and all(
                    self._compatible(metric, extra)
                    for extra in (inline, value_unit)
                    if extra is not None and extra != symbol
                )
            ):
                return ResolveResult(metric, score, candidates)
            if not self._compatible(metric, symbol):
                candidates.extend(self._by_unit(symbol))
        return ResolveResult(candidates=candidates, confidence=score)

    def _suggest(self, name: str, symbol: str) -> list[tuple[MeasurementType, float]]:
        gases = _gases(_words(name))
        if gases and "%" in symbol and "dissolved" in name:
            return sorted(
                (
                    (m, 0.0)
                    for m in self._metrics
                    if m.quantity_kind in {"outlet_gas_fraction", "inlet_gas_fraction"}
                    and _gases(_words(m.name)) == gases
                ),
                key=lambda pair: pair[0].code,
            )
        by_unit = self._by_unit(symbol)
        if by_unit and not _conflicts(name, by_unit[0][0], symbol):
            return by_unit
        near = [
            (metric, score)
            for metric, score in self.ranked(name, 3)
            if score >= 90 and _words(metric.name).startswith(_words(name) + " ")
        ]
        return near if len(near) > 1 else []

    def _by_unit(self, symbol: str) -> list[tuple[MeasurementType, float]]:
        unit = self._units.resolve_stated(symbol).unit
        if unit is None:
            return []
        compatible = [
            (m, 0.0)
            for m in self._metrics
            if (default := self._dimensions.get(m.code)) is not None
            and units_share_dimension(unit, default)
        ]
        return compatible if len(compatible) == 1 else []

    def ranked(self, column_name: str, limit: int) -> list[tuple[MeasurementType, float]]:
        """Rank suggestions for the picker without using a similarity score to bind."""
        name = _name(column_name)
        excluded = excluded_quantity_kinds(column_name)
        gases = _gases(_words(name))
        exact = self._exact.get(name, set())
        scored = []
        for metric in self._metrics:
            if metric.quantity_kind in excluded or gases - _gases(
                _words(f"{metric.code} {metric.name}")
            ):
                continue
            if metric in exact:
                score = 100.0
            elif metric.quantity_kind in CUMULATIVE_KINDS:
                continue
            else:
                score = max(fuzz.ratio(name, _fold(t)) for t in _terms(metric))
            scored.append((metric, score))
        scored.sort(key=lambda candidate: (-candidate[1], candidate[0].code))
        return scored[:limit]
