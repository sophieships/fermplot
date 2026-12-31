"""Resolve a channel against active catalogue terms and the unit it reports."""

import re
from dataclasses import dataclass, field

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.gas_references import excluded_quantity_kinds, is_gas_volume_rate, is_setpoint_label
from app.core.layout_profile import trailing_unit
from app.core.quantity_kinds import CUMULATIVE_KINDS, GAS_FLOW_KINDS
from app.core.record_producers import (
    NEUTRAL,
    REACTOR_TERMS,
    header_parts,
    is_wavelength,
    stated_unit,
)
from app.models.domain import MeasurementType, Species, Unit
from app.services.species_conversion import paired_root
from app.services.unit_conversion import conversion_root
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
        "DOT",
        "Dissolved oxygen tension",
        "O2 dissous",
        "Opløst ilt",
        "Gelöstsauerstoff",
        "Sauerstoffsättigung",
        "Sauerstoffpartialdruck",
        "pO2",
    ),
    "temperature": (
        "Temperatur",
        "Température",
        "Temperatura",
        "温度",
        "Vessel Temperature",
        "OPC_Temperature",
        "media_temp",
        "Temp.",
        "Reactor temperature",
        "Broth temperature",
        "Culture temp",
        "T",
    ),
    "agitation": (
        "Stir speed",
        "Rührerdrehzahl",
        "Vitesse d’agitation",
        "Velocidad de agitación",
        "撹拌速度",
        "OPC_AgitatorSpeed",
        "Stirrer",
        "Stirring",
        "Stirring speed",
        "Agitator",
        "Agitator speed",
        "Agitation speed",
        "Impeller speed",
        "Rührer",
        "Drehzahl",
        "Rührgeschwindigkeit",
        "Omrøring",
        "Omrøringshastighed",
        "Vitesse d'agitation",
        "Agitación",
        "N",
    ),
    "glucose": (
        "Gluc",
        "Glukose",
        "Glucosa",
        "グルコース",
        "D-Glucose",
        "Residual glucose",
        "Glucose conc.",
        "Dextrose",
        "Glucose résiduel",
    ),
    "vessel_volume": (
        "Liquid volume",
        "Reactor volume",
        "Volume",
        "V",
        "Working volume",
        "Culture volume",
        "Broth volume",
        "Volumen",
        "Volume réacteur",
    ),
    "total_cell_density": (
        "Total Cell Conc.",
        "TCD Mean",
        "Total",
        "TCD",
        "Total cells/mL",
        "Total cells",
        "Gesamtzellzahl",
    ),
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
        "Xv",
        "VCC",
        "Viable cells/mL",
        "Lebendzellzahl",
    ),
    "viability_percent": (
        "Viability Mean",
        "Viabilité",
        "Viabilidad",
        "Zellviabilität",
        "生存率",
        "Viable",
        "Viab.",
        "Viabilitet",
        "Viabilität",
        "Viabilidad celular",
        "Viabilité cellulaire",
    ),
    "lactate_conc": ("Lac", "Laktat", "Lactato", "乳酸", "L-Lactate", "Milchsäure"),
    "osmolality": ("Osm", "Osmo", "Osmolalité", "Osmolalität", "Osmolalidad"),
    "cell_diameter": (
        "Average diameter",
        "Estimated cell diameter",
        "Avg Diameter",
        "Avg. diameter Mean",
        "Avg. cell size",
        "Cell size",
    ),
    "dry_cell_weight": (
        "CDW",
        "DW",
        "Dry weight",
        "Cell dry weight",
        "BTM",
        "Biotrockenmasse",
        "Biomasse",
        "Biomasa",
        "Tørvægt",
        "Matière sèche",
        "Trockenmasse",
        "Peso seco",
        "X",
    ),
    "o2_percent": (
        "O2%",
        "OPC_O2_offgas",
        "Offgas O2",
        "Off gas O2",
        "O2 offgas",
        "O2 out",
        "Exhaust O2",
        "Abgas O2",
        "Abgas-O2",
    ),
    "co2_percent": (
        "CO2%",
        "OPC_CO2_offgas",
        "Offgas CO2",
        "Off gas CO2",
        "CO2 offgas",
        "CO2 out",
        "Exhaust CO2",
        "Abgas CO2",
        "Abluft CO2",
    ),
    "inlet_o2_percent": ("O2 fraction inlet",),
    "inlet_co2_percent": ("CO2 fraction inlet",),
    "ammonia_conc": ("NH4+", "Ammonium", "NH4", "Amonio"),
    "od_600": (
        "OD600nm",
        "OD 600 nm",
        "Optische Dichte",
        "Densité optique",
        "Densidad óptica",
        "DO600",
        "DO 600 nm",
    ),
    "acetate_conc": ("Acetat", "Essigsäure", "Acétate", "Acetato", "Eddikesyre"),
    "ethanol_conc": ("Etanol", "Éthanol"),
    "glycerol_conc": ("Glycerin",),
    "glutamine_conc": ("Glutamin", "L-Glutamine"),
    "lactose_conc": ("Laktose", "Lactosa"),
    "product_concentration": ("Titer", "Titre"),
    "cer": ("CPR",),
    "vessel_weight": ("Reactor weight", "Reaktorgewicht"),
    "feed_volume_rate": ("Feed rate", "Feed pump"),
    "feed_mass_rate": ("Feed rate", "Feed pump"),
    "airflow_lpm": (
        "Aeration",
        "Aeration rate",
        "Luftflow",
        "Débit d'air",
        "Begasung",
        "Luft",
        "Luftstrom",
        "Flujo de aire",
        "FAir",
    ),
}
_SUBSCRIPTS = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")


_REACTOR = rf"(?:{'|'.join(REACTOR_TERMS)})\s*\d+"
_PREFIX = re.compile(rf"^(?:{_REACTOR}|\d+)[ ./_:-]+")
_SUFFIX = re.compile(rf"[ ._:-]+(?!f\s*\d|tank){_REACTOR}$")
_FEED_KINDS = CUMULATIVE_KINDS | {
    "volume",
    "vessel_mass",
    "bottle_mass",
    "concentration",
    "density",
}
_NEUTRAL = "|".join(NEUTRAL - {"-"})
_TAG = re.compile(rf"^(?:{_NEUTRAL})[ ./_-]+|[ ._-]+(?:{_NEUTRAL}|act)$")
_LOOP = re.compile(r"^(ph|do|temp|temperature|fair|t|v|n)[ _]?\d{1,2}$")
_GASES = {"oxygen": "o2", "do": "o2", "do2": "o2", "carbon dioxide": "co2"}
# These units identify a quantity but still require a catalogue entry to convert values.
_UNCONVERTED = {
    "K": "C",
    "mg/dL": "g/L",
    "grams/L": "g/L",
    "gDW/L": "g/L",
    "gCDW/L": "g/L",
    "mbar": "kPa",
    "bar": "kPa",
    "Pa": "kPa",
    "ppm": "%",
    "percent": "%",
    "mol/L/h": "mmol/L*hr",
    "g/mL": "kg/L",
    "Pa·s": "cP",
    "mOsm": "mOsm/kg",
    "Rpm": "RPM",
    "ml/min": "L/h",
    "mL/min": "L/h",
}
_SATURATION = {"%do", "% sat", "%sat", "% air sat", "% air sat.", "% a.s.", "% air saturation"}
_DISPUTED = {"mv", "na", "rfu", "cells", "count", "counts", "% vol", "au"}
_DENSITY = {"live", "dead", "total", "viable cells", "live cell count", "total cells"}
_REQUIRED = {"t": "C", "n": "RPM", "x": "g/L", "v": "L", "viable": "%"}


def _fold(text: str) -> str:
    return " ".join(text.translate(_SUBSCRIPTS).casefold().split())


def _name(text: str) -> str:
    base = _fold(text)
    if re.fullmatch(r"v\d+\.(pv|value)", base):
        return "v"
    base = _SUFFIX.sub("", _PREFIX.sub("", base))
    if not re.fullmatch(r"probe [a-z0-9]+", base):
        base = _TAG.sub("", base)
    return _LOOP.sub(r"\1", base)


def direct_heading(header: str) -> bool:
    """Match without dropping a qualifier."""
    base, parts = header_parts(header, keep_qualifiers=True)
    return _name(base) == _fold(base) and not any(p.casefold() in NEUTRAL for p in parts)


def _words(text: str) -> str:
    return re.sub(r"[\W_]+", " ", _fold(text)).strip()


def _gases(words: str) -> set[str]:
    return {
        _GASES.get(gas, gas)
        for gas in re.findall(r"\b(?:do2?|oxygen|o2|co2|n2|h2o|carbon dioxide)\b", words)
    }


def _contradicts(term: str, metric: MeasurementType, species: set[str]) -> bool:
    """An explicit lab synonym may itself describe another species or role."""
    words = _words(term)
    target = _words(f"{metric.code} {metric.name} {metric.species or ''}")
    if (term, metric.code) in {
        ("ammonium", "ammonia_conc"),
        ("do 600 nm", "od_600"),
        ("co2 out", "co2_percent"),
        ("o2 out", "o2_percent"),
    }:
        return False
    if _gases(words) - _gases(target):
        return True
    if metric.species is not None and set(words.split()) & species - {
        metric.species,
        metric.reported_as,
    }:
        return True
    for role in (
        r"sd|std|stdev|standard deviation|sem",
        r"sp|setpoint|set point|soll",
        r"output|out|controller|state",
        r"signal|raw|mv|na|rfu",
    ):
        if bool(re.search(rf"\b({role})\b", words)) != bool(re.search(rf"\b({role})\b", target)):
            return True
    if "dissolved" in target and re.search(r"\b(off ?gas|inlet|outlet|exhaust)\b", words):
        return True
    if "gas_fraction" in (metric.quantity_kind or "") and re.search(
        r"\b(do|dissolved|saturation|flow)\b", words
    ):
        return True
    if metric.quantity_kind in GAS_FLOW_KINDS and "total volume" in words:
        return True
    if metric.quantity_kind == "volume" or metric.quantity_kind in CUMULATIVE_KINDS:
        return bool(re.search(r"\b(flow|rate)\b", words))
    return "count" in target.split() and "density" in words


@dataclass
class ResolveResult:
    """A candidate without a metric is a question, even if it is the only candidate."""

    metric: MeasurementType | None = None
    confidence: float = 0.0
    candidates: list[tuple[MeasurementType, float]] = field(default_factory=list)


class MetricResolver:
    """Match whole catalogue terms. Similarity only orders the review picker."""

    def __init__(self, db: Session, units: UnitResolver | None = None) -> None:
        self._units = units or load_unit_resolver(db)
        metrics = db.query(MeasurementType).filter(MeasurementType.is_active.is_(True)).all()
        self._prefix: dict[str, set[MeasurementType]] = {}
        self._exact: dict[str, set[MeasurementType]] = {}
        self._terms: dict[MeasurementType, set[str]] = {}
        self._dimensions: dict[str, Unit] = {}
        self._conflicts: set[tuple[str, MeasurementType]] = set()
        self._species = {code for code in db.scalars(select(Species.code)) if code.isalpha()}
        for metric in metrics:
            if (unit := self._units.binding_by_id(metric.default_unit_id)) is not None:
                self._dimensions[metric.code] = unit
            terms: set[str] = set()
            self._terms[metric] = terms
            self._prefix.setdefault(_fold(metric.name).split(" ")[0], set()).add(metric)
            for term in (
                metric.code,
                metric.name,
                *(metric.alternative_names or []),
                *_EXPORT_TERMS.get(metric.code, ()),
            ):
                key = _fold(term)
                suffix = trailing_unit(term)
                if suffix is not None:
                    unit = self._units.resolve_stated(suffix).unit
                    if unit is not None:
                        self._dimensions.setdefault(metric.code, unit)
                    if unit is not None or is_gas_volume_rate(suffix):
                        key = _fold(header_parts(term)[0])
                if not key:
                    continue
                terms.add(key)
                self._exact.setdefault(key, set()).add(metric)
                if _contradicts(key, metric, self._species):
                    self._conflicts.add((key, metric))

    def _root(self, symbol: str) -> str | None:
        unit = self._units.resolve_stated(symbol).unit
        return conversion_root(unit).symbol if unit is not None else _UNCONVERTED.get(symbol)

    def _known_symbol(self, symbol: str) -> bool:
        return (
            self._root(symbol) is not None
            or is_gas_volume_rate(symbol)
            or symbol in {"vvm", "SLPM"}
            or symbol.casefold() in _DISPUTED
        )

    def csv_unit(self, header: str, raw: str | None) -> str | None:
        """An unknown annotation must block use of the metric's default scale."""
        base, parts = header_parts(header)
        for part in parts:
            if is_wavelength(base, part) or is_setpoint_label(part):
                continue
            if not self._known_symbol(part):
                return stated_unit(part)
            raw = stated_unit(part)
        return raw

    def _compatible(self, metric: MeasurementType, name: str, symbol: str) -> bool:
        code = metric.code
        root = self._root(symbol)
        if (name, metric) in self._conflicts:
            return False
        if code == "foam_proxy" and symbol:
            return False
        if symbol == "ppm" and "gas_fraction" not in (metric.quantity_kind or ""):
            return False
        if name in _REQUIRED:
            return root == _REQUIRED[name]
        if len(name) == 1 and not symbol:
            return False
        if name in _DENSITY or ("count" in name.split() and "count" not in _words(metric.name)):
            return root in {"10^6 cells/mL", "cells/L"}
        if (
            name in {"ammonium", "amonio", "nh4", "nh4+"} or (name == "glu" and symbol)
        ) and root != "mM":
            return False
        if (
            (name == "oxygen" and code == "o2_percent")
            or name in {"o2 in", "co2 in"}
            or (name == "product" and not symbol)
        ):
            return False
        if name == "po2":
            return root == ("%" if code == "do" else "kPa")
        if name in {"feed rate", "feed pump"}:
            return root == ("g/h" if code == "feed_mass_rate" else "L/h")
        if not symbol:
            return True
        if symbol.casefold() in _SATURATION:
            return code == "do"
        if "vol" in symbol.casefold() and "%" in symbol:
            return "gas_fraction" in (metric.quantity_kind or "")
        if metric.quantity_kind in GAS_FLOW_KINDS:
            return is_gas_volume_rate(symbol) or root == "mol/h" or symbol in {"vvm", "SLPM"}
        if root is None or symbol.casefold() in _DISPUTED - {"au"}:
            return False
        canonical = self._dimensions.get(code)
        if canonical is None:
            return (
                root != "AU"
                or "od" in _words(code).split()
                or metric.quantity_kind == "optical_density"
            )
        expected = conversion_root(canonical).symbol
        return root == expected or (metric.species is not None and paired_root(expected) == root)

    def resolve(
        self, column_name: str, unit_symbol: str | None = None, *, source_header: str | None = None
    ) -> ResolveResult:
        """Consume every annotation before matching a channel or long-table tag."""
        base, parts = header_parts(column_name)
        if re.search(r"[])]\s+[^[(,]+$", column_name.strip()):
            return ResolveResult()
        name = _fold(base) if _fold(base) in self._exact else _name(base)
        if source_header is not None and source_header != column_name:
            value, annotations = header_parts(source_header)
            if _words(value) not in {
                "value",
                "values",
                "reading",
                "measurement",
                "result",
                "measured value",
            }:
                return self._question(self._exact.get(name, set()))
            parts.extend(annotations)
        if unit_symbol is not None and unit_symbol.casefold() not in NEUTRAL:
            parts.append(unit_symbol)
        symbols = set(parts)
        wavelengths = {s for s in symbols if is_wavelength(name, s)}
        if wavelengths and name in {"absorbance", "d.o.", "do"}:
            name = "od600"
        symbols -= wavelengths
        if name == "od" and not wavelengths and symbols == {"%"}:
            name = "do"
        if not symbols and name in {"volume", "od"} and _fold(base) != name:
            return ResolveResult()
        matches = self._exact.get(name, set())
        if not matches:
            if name in {"dissolved co2", "dissolved carbon dioxide"}:
                return self._question(
                    {
                        m
                        for m in self._terms
                        if m.code in {"pco2", "inlet_co2_percent", "co2_percent"}
                    }
                )
            if re.fullmatch(r"probe [a-z0-9]+", name):
                return self._question(
                    {
                        m
                        for m in self._terms
                        if symbols
                        and m.code in self._dimensions
                        and all(self._compatible(m, name, s) for s in symbols)
                    }
                )
            return self._suggest(name)
        if (
            re.match(r"^\d+\s+\w", base)
            or (
                re.match(r"^f\s*\d+[ ./_:-]", _fold(base))
                and any(m.quantity_kind in _FEED_KINDS for m in matches)
            )
            or any(not self._known_symbol(s) for s in symbols)
        ):
            return self._question(matches)
        if len(symbols) > 1:
            # Sharing a dimension does not resolve two different scales for one value.
            supplied = {self._units.resolve_stated(s).unit for s in symbols}
            if len(supplied) != 1 or None in supplied:
                return self._question(matches)
        valid = [m for m in matches if all(self._compatible(m, name, s) for s in symbols or {""})]
        if len(valid) == 1 and (len(matches) == 1 or name in {"po2", "feed rate", "feed pump"}):
            return ResolveResult(valid[0], 100.0, [(valid[0], 100.0)])
        return self._question(matches)

    @staticmethod
    def _question(matches: set[MeasurementType]) -> ResolveResult:
        return ResolveResult(
            candidates=[(m, 100.0) for m in sorted(matches, key=lambda m: m.code)], confidence=100.0
        )

    def _suggest(self, name: str) -> ResolveResult:
        if name == "weight":
            return self._question(
                {m for m in self._terms if m.quantity_kind in {"vessel_mass", "bottle_mass"}}
            )
        prefix = self._prefix.get(name, set())
        if len(prefix) > 1:
            return self._question(prefix)
        for duplicate in re.finditer(r"([a-z])\1", name):
            term = name[: duplicate.start()] + name[duplicate.start() + 1 :]
            if len(term) >= 5 and term in self._exact:
                return self._question(
                    {m for m in self._exact[term] if m.quantity_kind not in CUMULATIVE_KINDS}
                )
        return ResolveResult()

    def ranked(self, column_name: str, limit: int) -> list[tuple[MeasurementType, float]]:
        """Rank suggestions for review."""
        name = _name(header_parts(column_name)[0])
        excluded = excluded_quantity_kinds(column_name)
        exact = self._exact.get(name, set())
        scored = []
        for metric, terms in self._terms.items():
            if metric.quantity_kind in excluded:
                continue
            if metric in exact:
                score = 100.0
            elif metric.quantity_kind in CUMULATIVE_KINDS:
                continue
            else:
                score = max(fuzz.ratio(name, t) for t in terms)
            scored.append((metric, score))
        scored.sort(key=lambda candidate: (-candidate[1], candidate[0].code))
        return scored[:limit]
