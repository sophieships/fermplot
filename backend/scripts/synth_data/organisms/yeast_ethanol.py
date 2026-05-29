"""Saccharomyces fed-batch ethanol process simulator."""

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
    """Simulate high-glucose yeast ethanol fermentation."""
    productivity_mod, growth_mod, oxygen_mod, operator_mod = process_noise(recipe)
    duration = recipe.duration_h or 48.0
    dt = recipe.dt_h or 0.05
    final_ethanol = bounded(135.0 * productivity_mod, 70.0, 155.0)
    rows: list[dict[str, float]] = []
    glucose_delivered_kg = 0.0
    base_weight_kg = 0.0

    for idx in range(int(duration / dt) + 1):
        t = idx * dt
        pulse_count = sum(1 for pulse in [8.0, 16.0, 24.0, 32.0] if t >= pulse)
        glucose_delivered_kg = pulse_count * recipe.scale_l * 0.07 * operator_mod
        biomass = bounded(0.8 + 15.5 * growth_mod * logistic(t, 13.0, 4.5), 0.6, 22.0)
        ethanol = final_ethanol * shifted_logistic(t, 23.0, 9.0)
        glycerol = bounded(1.0 + 5.5 * logistic(t, 27.0, 9.0) / productivity_mod, 0.2, 11.0)
        glucose = bounded(130.0 - 2.25 * t + 35.0 * pulse_count, 22.0, 180.0)
        viability = bounded(98.0 - 18.0 * logistic(ethanol, 105.0, 18.0), 65.0, 99.0)
        if recipe.anomaly_profile == "underperforming":
            viability -= 8.0 * logistic(t, 30.0, 5.0)
            ethanol *= 0.72
            glycerol *= 1.35
        co2_rate = 35.0 + 180.0 * bell(t, 22.0, 11.0) * oxygen_mod
        do_percent = bounded(
            15.0 + 42.0 * logistic(t, 36.0, 5.0) - 8.0 * bell(t, 18.0, 8.0),
            0.5,
            65.0,
        )
        agitation = bounded(180.0 + max(0.0, 35.0 - do_percent) * 10.0, 180.0, 650.0)
        base_weight_kg += 0.0003 * max(0.0, 4.8 - (4.9 - 0.012 * ethanol)) * dt
        volume_l = recipe.scale_l + glucose_delivered_kg * 0.55
        rows.append(
            {
                "Time (h)": t,
                "OD 600": biomass / 0.45,
                "Dry Cell Weight (g/L)": biomass,
                "Product Concentration (g/L)": ethanol,
                "DO (%)": do_percent,
                "Glucose Delivered (kg)": glucose_delivered_kg,
                "Feed Delivered (kg)": glucose_delivered_kg,
                "CER (mmol/L*hr)": co2_rate,
                "OUR (mmol/L*hr)": co2_rate * 0.12,
                "Vessel Weight (kg)": volume_l,
                "pH": bounded(4.9 - 0.004 * ethanol + 0.08 * bell(t, 8.0, 4.0), 3.6, 5.2),
                "Temperature (C)": 32.0,
                "Agitation (RPM)": agitation,
                "Base Weight (kg)": base_weight_kg,
                "Vessel Volume (L)": volume_l,
                "Glucose (g/L)": glucose,
                "Ethanol (g/L)": ethanol,
                "Glycerol (g/L)": glycerol,
                "Viability (%)": viability,
                "Productivity (g/L/h)": ethanol / t if t > 0 else 0.0,
                "Yield (%)": bounded(41.0 * productivity_mod - 0.45 * glycerol, 18.0, 49.0),
            }
        )

    phases = default_phases(recipe, production_start_h=recipe.feed_start_h)
    events = default_events(recipe, {"harvest": duration})
    groups = standard_groups(
        ["OD 600", "Dry Cell Weight (g/L)", "Product Concentration (g/L)", "Viability (%)"],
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
        ["Glucose (g/L)", "Ethanol (g/L)", "Glycerol (g/L)", "Productivity (g/L/h)", "Yield (%)"],
    )
    final = rows[-1]
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "literature_anchor": "Saccharomyces high-glucose fed-batch ethanol",
            "final_ethanol_target_g_per_L": round(final_ethanol, 3),
        },
        truth_metrics={
            "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
            "final_ethanol_g_per_L": round(final["Ethanol (g/L)"], 3),
            "final_glycerol_g_per_L": round(final["Glycerol (g/L)"], 3),
            "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
        },
        balance={"carbon_closure_fraction": 0.0, "gas_closure_fraction": 0.0},
        phases=phases,
        events=events,
        series_groups=groups,
    )
