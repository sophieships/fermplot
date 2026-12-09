"""The scoring spec of one run's element closure: its species entries, gas form and catalogue.

Each column that names a species with a formula is one species entry; the corpus's oxygen
uptake and carbon dioxide evolution rates are the rates form, divided by the vessel volume
(``docs/analysis-scoring.md``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from app.core.composition import Formula, FormulaKind, mass_from_amount, read_formula
from app.schemas.balance_roles import SpeciesIdentity
from app.schemas.balance_specs import (
    BalanceRole,
    ClosureCalculation,
    ClosureParameters,
    ScientificSpecV2,
    SpeciesEntry,
)
from app.schemas.gas_specs import RatesGas
from app.schemas.scientific_specs import SpecInput
from app.services.balance.evaluator.closure import evaluate_closure
from app.services.balance.evaluator.results import BalanceResult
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
    ScoringMetrics,
    vessel_facts,
)
from scripts.analysis_scoring.corpus import CorpusRun

Element = Literal["carbon", "electrons"]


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
    """Read the composition recorded at generation, including the run's ash fraction."""
    biomass = run.truth["balance"]["element_closure"]["biomass"]
    return read_formula(
        biomass["formula"], FormulaKind.EMPIRICAL, ash_fraction=biomass["ash_fraction"]
    )


class ClosureSpec:
    """The scoring spec of one run's closure: its inputs, metrics and catalogue facts."""

    def __init__(self, run: CorpusRun, element: Element) -> None:
        self.metrics = ScoringMetrics()
        self.columns: set[str] = set()
        self.species: dict[str, SpeciesIdentity] = {
            code: SpeciesIdentity(formula, "not_known") for code, formula in _GAS_SPECIES.items()
        }
        volume_readings = run.channels.get(VOLUME)
        self.facts, self.channels = vessel_facts(run)
        inputs: dict[BalanceRole, SpecInput] = {}
        if SAMPLED_VOLUME in run.channels:
            sampled = run.channels[SAMPLED_VOLUME]
            self.columns.add(SAMPLED_VOLUME)
            inputs["sampled_volume"] = self.metrics.add(
                "cumulative_volume_withdrawn", None, sampled
            )
        entries = []
        for column, (code, formula, molar) in _CLOSURE_COLUMNS.items():
            readings = run.channels.get(column)
            if readings is None or not readings.values:
                continue
            self.columns.add(column)
            formula = _run_biomass(run) if formula is None else formula
            self.species[code] = SpeciesIdentity(formula, "not_known")
            scale = mass_from_amount(formula, 1 / MMOL_PER_MOL) if molar else 1.0
            concentration = self.metrics.add("concentration", code, readings, scale)
            delivery_column = _DELIVERED_COLUMNS.get(code)
            if delivery_column is not None and delivery_column in run.channels:
                self.columns.add(delivery_column)
                kind = "cumulative_amount_delivered"
                delivered = self.metrics.add(
                    kind, code, run.channels[delivery_column], GRAMS_PER_KG
                )
                entries.append(
                    SpeciesEntry(inputs={"concentration": concentration, "delivered": delivered})
                )
            else:
                entries.append(SpeciesEntry(inputs={"concentration": concentration}))
        gas = None
        if OUR in run.channels and CER in run.channels:
            self.columns.update((OUR, CER))
            gas = RatesGas(
                form="rates",
                oxygen_uptake=self.metrics.rate(
                    "volumetric_consumption_rate", "oxygen", run.channels[OUR], volume_readings
                ),
                carbon_dioxide_release=self.metrics.rate(
                    "volumetric_evolution_rate",
                    "carbon_dioxide",
                    run.channels[CER],
                    volume_readings,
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

    def evaluate(self) -> BalanceResult:
        """Return ``closure:v1`` on the run's readings."""
        return evaluate_closure(
            self.spec,
            self.metrics.inputs(self.spec),
            self.metrics.identities,
            self.species,
            facts=self.facts,
            channels=self.channels,
        )
