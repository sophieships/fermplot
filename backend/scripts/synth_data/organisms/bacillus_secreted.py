"""Bacillus secreted-protein fed-batch process simulator."""

from __future__ import annotations

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.parametric import (
    CleanSimulation,
    bell,
    bounded,
    default_events,
    default_phases,
    logistic,
    process_noise,
    round_rows,
    shifted_logistic,
    standard_groups,
)


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate Bacillus extracellular protein secretion with protease risk."""
    productivity_mod, growth_mod, oxygen_mod, operator_mod = process_noise(recipe)
    duration = recipe.duration_h or 72.0
    dt = recipe.dt_h or 0.05
    target_titer = bounded(18.0 * productivity_mod, 4.0, 28.0)
    rows: list[dict[str, float]] = []
    feed_kg = 0.0
    base_kg = 0.0

    for idx in range(int(duration / dt) + 1):
        t = idx * dt
        biomass = bounded(0.4 + 38.0 * growth_mod * logistic(t, 16.0, 5.5), 0.3, 55.0)
        protease = bounded(0.1 + 1.1 * logistic(t, 44.0, 7.0), 0.0, 2.5)
        product = target_titer * shifted_logistic(t, 30.0, 9.5) * (1.0 - 0.12 * protease)
        if recipe.anomaly_profile == "underperforming":
            protease += 1.2 * logistic(t, 36.0, 5.0)
            product *= 0.58
        glucose = bounded(18.0 * (1.0 - logistic(t, 10.0, 3.0)) + 1.2, 0.05, 20.0)
        nitrogen = bounded(6.0 - 4.8 * logistic(t, 24.0, 8.0), 0.2, 7.0)
        acetate = bounded(0.6 + 4.2 * bell(t, 18.0, 7.0) * (1.1 if biomass > 25 else 1.0), 0.0, 7.0)
        feed_kg += max(0.0, 0.012 * biomass * dt / 1000.0 * recipe.scale_l)
        foam = bounded(0.05 + 0.012 * product + 0.08 * protease, 0.0, 0.9)
        our = 25.0 + 8.5 * biomass * oxygen_mod
        cer = our * (0.92 + 0.02 * acetate)
        do_percent = bounded(62.0 - our / 18.0 + 18.0 * logistic(t, 30.0, 8.0), 10.0, 95.0)
        agitation = bounded(320.0 + max(0.0, 42.0 - do_percent) * 15.0, 300.0, 1100.0)
        base_kg += 0.0012 * biomass * dt / 24.0
        volume_l = recipe.scale_l + feed_kg * 0.9
        rows.append(
            {
                "Time (h)": t,
                "OD 600": biomass / 0.42,
                "Dry Cell Weight (g/L)": biomass,
                "Product Concentration (g/L)": bounded(product, 0.0, 35.0),
                "DO (%)": do_percent,
                "Glucose Delivered (kg)": feed_kg * operator_mod,
                "Feed Delivered (kg)": feed_kg * operator_mod,
                "CER (mmol/L*hr)": cer,
                "OUR (mmol/L*hr)": our,
                "Vessel Weight (kg)": volume_l,
                "pH": bounded(6.9 - 0.03 * acetate + 0.04 * operator_mod, 6.25, 7.25),
                "Temperature (C)": 34.0,
                "Agitation (RPM)": agitation,
                "Base Weight (kg)": base_kg,
                "Vessel Volume (L)": volume_l,
                "Glucose (g/L)": glucose,
                "Total Nitrogen (g/L)": nitrogen,
                "Acetate (g/L)": acetate,
                "Protease Activity (AU/mL)": protease,
                "Foam Proxy": foam,
                "Productivity (g/L/h)": product / t if t > 0 else 0.0,
                "Yield (%)": bounded(34.0 * productivity_mod - 2.0 * protease, 5.0, 48.0),
            }
        )

    phases = default_phases(recipe, production_start_h=recipe.feed_start_h)
    events = default_events(recipe, {"harvest": duration})
    groups = standard_groups(
        ["OD 600", "Dry Cell Weight (g/L)", "Product Concentration (g/L)"],
        [
            "DO (%)",
            "Glucose Delivered (kg)",
            "Feed Delivered (kg)",
            "CER (mmol/L*hr)",
            "OUR (mmol/L*hr)",
            "Vessel Weight (kg)",
            "pH",
            "Temperature (C)",
            "Agitation (RPM)",
            "Base Weight (kg)",
            "Vessel Volume (L)",
        ],
        [
            "Glucose (g/L)",
            "Total Nitrogen (g/L)",
            "Acetate (g/L)",
            "Protease Activity (AU/mL)",
            "Foam Proxy",
            "Productivity (g/L/h)",
            "Yield (%)",
        ],
    )
    final = rows[-1]
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "literature_anchor": "Bacillus fed-batch extracellular protein secretion",
            "target_titer_g_per_L": round(target_titer, 3),
        },
        truth_metrics={
            "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
            "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
            "max_protease_AU_per_mL": round(max(r["Protease Activity (AU/mL)"] for r in rows), 3),
            "max_foam_proxy": round(max(r["Foam Proxy"] for r in rows), 3),
        },
        balance={"carbon_closure_fraction": 0.0, "gas_closure_fraction": 0.0},
        phases=phases,
        events=events,
        series_groups=groups,
    )
