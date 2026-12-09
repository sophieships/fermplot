"""The corpus columns the scored quantities read, and a column as one input of the evaluator."""

from __future__ import annotations

from uuid import UUID

from app.schemas.balance_roles import MetricIdentity
from app.schemas.balance_specs import ScientificSpecV2, spec_inputs
from app.schemas.gas_specs import RateSpec
from app.schemas.run_volumes import RunVolumeSourceDeclare
from app.schemas.scientific_specs import SpecInput
from app.services.balance.kernel import OpeningContext, Series
from app.services.balance.run_facts import RunFacts
from app.services.scientific_methods import Observation, ResolvedAcquisition, RunEvaluationInput
from scripts.analysis_scoring.corpus import CorpusRun, Readings

DRY_CELL_WEIGHT = "Dry Cell Weight (g/L)"
VIABLE_CELL_DENSITY = "Viable Cell Density (10^6 cells/mL)"
BIOMASS_COLUMNS = (DRY_CELL_WEIGHT, VIABLE_CELL_DENSITY)
GLUCOSE = "Glucose (g/L)"
ETHANOL = "Ethanol (g/L)"
VOLUME = "Vessel Volume (L)"
SAMPLED_VOLUME = "Sampled Volume (L)"
GLUCOSE_DELIVERED = "Glucose Delivered (kg)"
VESSEL_WEIGHT = "Vessel Weight (kg)"
FEED_DELIVERED = "Feed Delivered (kg)"
BASE_DELIVERED = "Base Weight (kg)"
OUR = "OUR (mmol/L*hr)"
CER = "CER (mmol/L*hr)"
GRAMS_PER_KG = 1000.0
MMOL_PER_MOL = 1000.0
MAX_BRACKET_GAP_HOURS = 0.5

SERIES = UUID(int=0)


def biomass_readings(run: CorpusRun) -> Readings | None:
    """Return dry weight or, if unavailable, viable cell density from a run."""
    for column in BIOMASS_COLUMNS:
        readings = run.channels.get(column)
        if readings is not None and readings.values:
            return readings
    return None


def vessel_facts(run: CorpusRun) -> tuple[RunFacts, dict[UUID, Series]]:
    """Build the run facts and working-volume channel for a generated run."""
    volume = run.channels.get(VOLUME)
    facts = RunFacts(
        OpeningContext(SERIES),
        volume=RunVolumeSourceDeclare(
            source="measured", metric_id=SERIES, reading="ungassed_volume"
        ),
        operation_mode=run.truth.get("operation_mode"),
    )
    return facts, {} if volume is None else {SERIES: Series(volume.times_hours, volume.values)}


def run_input(readings: Readings | None, scale: float = 1.0) -> RunEvaluationInput:
    """Return a column's readings, times ``scale``, as one run's good observations."""
    observations = (
        []
        if readings is None
        else [
            Observation(
                origin_id=str(index),
                acquisition_id=SERIES,
                quality="good",
                value=value * scale,
                time_hours=time,
            )
            for index, (time, value) in enumerate(
                zip(readings.times_hours, readings.values, strict=True)
            )
        ]
    )
    return RunEvaluationInput(
        run_id=SERIES,
        acquisition=ResolvedAcquisition(SERIES),
        values_unit_id=SERIES,
        observations=observations,
    )


class ScoringMetrics:
    """The metrics one scoring spec reads: each metric's identity and its column's readings."""

    def __init__(self) -> None:
        self.identities: dict[UUID, MetricIdentity] = {}
        self.readings: dict[UUID, RunEvaluationInput] = {}

    def add(
        self,
        kind: str,
        species: str | None,
        readings: Readings | None,
        scale: float = 1.0,
        *,
        canonical_symbol: str | None = None,
    ) -> SpecInput:
        """Register one metric over ``readings`` times ``scale`` and return its spec input."""
        metric = UUID(int=len(self.identities) + 1)
        self.identities[metric] = MetricIdentity(kind, species, canonical_symbol=canonical_symbol)
        self.readings[metric] = run_input(readings, scale)
        return SpecInput(metric_id=metric, source_kind="measurements")

    def rate(
        self, kind: str, species: str, rates: Readings | None, volume: Readings | None
    ) -> RateSpec:
        """Register a gas rate in mmol/L/h, divided by the vessel volume, as mol/L/h."""
        rate = self.add(kind, species, rates, 1 / MMOL_PER_MOL)
        return RateSpec(rate=rate, sign="as_named", divided_by=self.add("volume", None, volume))

    def inputs(self, spec: ScientificSpecV2) -> dict[str, RunEvaluationInput]:
        """Return the readings of every input ``spec`` names, keyed by its path."""
        return {key: self.readings[given.metric_id] for key, given in spec_inputs(spec).items()}
