"""The corpus columns the scored quantities read, and a column as one input of the evaluator."""

from __future__ import annotations

from uuid import UUID

from app.services.scientific_methods import Observation, ResolvedAcquisition, RunEvaluationInput
from scripts.analysis_scoring.corpus import Readings

DRY_CELL_WEIGHT = "Dry Cell Weight (g/L)"
BIOMASS_COLUMNS = (DRY_CELL_WEIGHT, "Viable Cell Density (10^6 cells/mL)")
GLUCOSE = "Glucose (g/L)"
ETHANOL = "Ethanol (g/L)"
VOLUME = "Vessel Volume (L)"
SAMPLED_VOLUME = "Sampled Volume (L)"
GLUCOSE_DELIVERED = "Glucose Delivered (kg)"
OUR = "OUR (mmol/L*hr)"
CER = "CER (mmol/L*hr)"
GRAMS_PER_KG = 1000.0
MMOL_PER_MOL = 1000.0
MAX_BRACKET_GAP_HOURS = 0.5

SERIES = UUID(int=0)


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
