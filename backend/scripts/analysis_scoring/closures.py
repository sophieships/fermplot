"""The scoring spec of one run's element closure: its species entries, gas form and catalogue.

Each column that names a species with a formula is one species entry; the corpus's oxygen
uptake and carbon dioxide evolution rates are the rates form, divided by the vessel volume
(``docs/analysis-scoring.md``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal
from uuid import UUID

from app.core.composition import Formula, FormulaKind, mass_from_amount, read_formula
from app.schemas.balance_specs import (
    ClosureCalculation,
    ClosureParameters,
    MetricIdentity,
    ScientificSpecV2,
    SpeciesEntry,
    SpeciesIdentity,
    spec_inputs,
)
from app.schemas.gas_specs import RatesGas, RateSpec
from app.schemas.scientific_specs import SpecInput
from app.services.scientific_balance import BalanceResult
from app.services.scientific_closure import evaluate_closure
from app.services.scientific_methods import RunEvaluationInput
from scripts.analysis_scoring.columns import (
    CER,
    DRY_CELL_WEIGHT,
    ETHANOL,
    GLUCOSE,
    GLUCOSE_DELIVERED,
    GRAMS_PER_KG,
    MAX_BRACKET_GAP_HOURS,
    MMOL_PER_MOL,
    OUR,
    SAMPLED_VOLUME,
    VOLUME,
    run_input,
)
from scripts.analysis_scoring.corpus import CorpusRun, Readings

Element = Literal["carbon", "nitrogen", "electrons"]


def _molecular(formula: str, charge: int = 0) -> Formula:
    return read_formula(formula, FormulaKind.MOLECULAR, charge=charge)


GLUCOSE_FORMULA = _molecular("C6H12O6")
ETHANOL_FORMULA = _molecular("C2H6O")


# Each column a closure reads: the species of the product's catalogue it measures, that
# species' formula, and whether the column holds mmol/L. Product, amino acid and viable
# cell columns name no species with a formula, so a closure reads none of them.
_CLOSURE_COLUMNS: Mapping[str, tuple[str, Formula | None, bool]] = {
    DRY_CELL_WEIGHT: ("biomass", None, False),
    GLUCOSE: ("glucose", GLUCOSE_FORMULA, False),
    "Glycerol (g/L)": ("glycerol", _molecular("C3H8O3"), False),
    "Methanol (g/L)": ("methanol", _molecular("CH4O"), False),
    "Lactose (g/L)": ("lactose", _molecular("C12H22O11"), False),
    "Acetate (g/L)": ("acetate", _molecular("C2H3O2", -1), False),
    "Lactate (g/L)": ("lactate", _molecular("C3H5O3", -1), False),
    ETHANOL: ("ethanol", ETHANOL_FORMULA, False),
    "Penicillin (g/L)": ("penicillin", _molecular("C16H18N2O4S"), False),
    "Total Nitrogen (g/L)": ("nitrogen", _molecular("N"), False),
    "Glutamine (mM)": ("glutamine", _molecular("C5H10N2O3"), True),
    "Ammonia (mM)": ("ammonia", _molecular("H3N"), True),
}
_DELIVERED_COLUMNS: Mapping[str, str] = {
    "glucose": GLUCOSE_DELIVERED,
    "glycerol": "Glycerol Delivered (kg)",
    "methanol": "Methanol Delivered (kg)",
}
_GAS_SPECIES: Mapping[str, Formula] = {
    "oxygen": _molecular("O2"),
    "carbon_dioxide": _molecular("CO2"),
}


def _run_biomass(run: CorpusRun) -> Formula:
    biomass = run.truth["balance"]["element_closure"]["biomass"]
    return read_formula(
        biomass["formula"], FormulaKind.EMPIRICAL, ash_fraction=biomass["ash_fraction"]
    )


class ClosureSpec:
    """The scoring spec of one run's closure: its inputs, metrics and catalogue facts."""

    def __init__(self, run: CorpusRun, element: Element) -> None:
        self.metrics: dict[UUID, MetricIdentity] = {}
        self.readings: dict[UUID, RunEvaluationInput] = {}
        self.species: dict[str, SpeciesIdentity] = {
            code: SpeciesIdentity(formula, "not_known") for code, formula in _GAS_SPECIES.items()
        }
        volume = self._metric("volume", None, run.channels.get(VOLUME))
        inputs = {"volume": volume}
        if SAMPLED_VOLUME in run.channels:
            sampled = run.channels[SAMPLED_VOLUME]
            inputs["sampled_volume"] = self._metric("cumulative_volume_withdrawn", None, sampled)
        entries = []
        for column, (code, formula, molar) in _CLOSURE_COLUMNS.items():
            readings = run.channels.get(column)
            if readings is None or not readings.values:
                continue
            formula = _run_biomass(run) if formula is None else formula
            self.species[code] = SpeciesIdentity(formula, "not_known")
            scale = mass_from_amount(formula, 1 / MMOL_PER_MOL) if molar else 1.0
            entry = {"concentration": self._metric("concentration", code, readings, scale)}
            delivered = run.channels.get(_DELIVERED_COLUMNS.get(code, ""))
            if delivered is not None:
                kind = "cumulative_amount_delivered"
                entry["delivered"] = self._metric(kind, code, delivered, GRAMS_PER_KG)
            entries.append(SpeciesEntry(inputs=entry))
        gas = None
        if element != "nitrogen" and OUR in run.channels and CER in run.channels:
            gas = RatesGas(
                form="rates",
                oxygen_uptake=self._rate("volumetric_consumption_rate", "oxygen", run, OUR),
                carbon_dioxide_release=self._rate(
                    "volumetric_evolution_rate", "carbon_dioxide", run, CER
                ),
            )
        self.spec = ScientificSpecV2(
            schema_version=2,
            inputs=inputs,
            species=tuple(entries),
            gas=gas,
            calculation=ClosureCalculation(
                method="closure:v1",
                parameters=ClosureParameters(
                    max_bracket_gap_hours=MAX_BRACKET_GAP_HOURS, element=element
                ),
            ),
        )

    def _metric(
        self, kind: str, species: str | None, readings: Readings | None, scale: float = 1.0
    ) -> SpecInput:
        metric = UUID(int=len(self.metrics) + 1)
        self.metrics[metric] = MetricIdentity(kind, species)
        self.readings[metric] = run_input(readings, scale)
        return SpecInput(metric_id=metric, source_kind="measurements")

    def _rate(self, kind: str, species: str, run: CorpusRun, column: str) -> RateSpec:
        rate = self._metric(kind, species, run.channels[column], 1 / MMOL_PER_MOL)
        volume = self._metric("volume", None, run.channels.get(VOLUME))
        return RateSpec(rate=rate, sign="as_named", divided_by=volume)

    def evaluate(self) -> BalanceResult:
        """Return ``closure:v1`` on the run's readings."""
        inputs = {
            key: self.readings[given.metric_id] for key, given in spec_inputs(self.spec).items()
        }
        return evaluate_closure(self.spec, inputs, self.metrics, self.species)
