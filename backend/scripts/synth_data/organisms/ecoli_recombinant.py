"""E. coli recombinant protein/plasmid simulator with acetate overflow."""

from __future__ import annotations

from dataclasses import replace

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.ecoli_glucose import (
    ASSAY_METRICS,
    OFFLINE_METRICS,
    PROCESS_METRICS,
)
from scripts.synth_data.organisms.ecoli_glucose import simulate_clean as simulate_ecoli_glucose
from scripts.synth_data.organisms.parametric import CleanSimulation, logistic, standard_groups


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Reuse the mechanistic E. coli model with recombinant-process metadata."""
    clean = simulate_ecoli_glucose(recipe)
    rows: list[dict[str, float]] = []
    for row in clean.rows:
        induced = row["Time (h)"] >= recipe.induction_h
        oxygen_stress = max(0.0, 45.0 - row["DO (%)"]) / 45.0
        carbon_excess = max(0.0, row["Glucose (g/L)"] - 0.8) / 8.0
        overflow_onset = logistic(row["Time (h)"], recipe.feed_start_h + 2.0, 2.5)
        acetate = min(8.0, 0.05 + 5.5 * oxygen_stress + 1.4 * carbon_excess * overflow_onset)
        if induced:
            acetate += min(1.5, 0.04 * (row["Time (h)"] - recipe.induction_h))
        rows.append({**row, "Acetate (g/L)": round(acetate, 6)})
    truth_metrics = {
        **clean.truth_metrics,
        "max_acetate_g_per_L": round(max(row["Acetate (g/L)"] for row in rows), 3),
    }
    # Recombinant runs report aerobic gas exchange (OUR) and acetate overflow on
    # top of the shared glucose layout.
    series_groups = standard_groups(
        OFFLINE_METRICS,
        [*PROCESS_METRICS, "OUR (mmol/L*hr)"],
        [*ASSAY_METRICS, "Acetate (g/L)"],
    )
    return replace(clean, rows=rows, truth_metrics=truth_metrics, series_groups=series_groups)
