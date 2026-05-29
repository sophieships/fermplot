"""Komagataella/Pichia glycerol-to-methanol protein process simulator."""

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
    """Simulate glycerol fed-batch followed by methanol induction."""
    productivity_mod, growth_mod, oxygen_mod, operator_mod = process_noise(recipe)
    duration = recipe.duration_h or 120.0
    dt = recipe.dt_h or 0.1
    methanol_start = recipe.induction_h
    final_product = bounded(1.6 * productivity_mod, 0.2, 3.2)
    rows: list[dict[str, float]] = []
    cumulative_glycerol_kg = 0.0
    cumulative_methanol_kg = 0.0
    base_weight_kg = 0.0

    for idx in range(int(duration / dt) + 1):
        t = idx * dt
        glycerol_phase = t < methanol_start
        biomass = bounded(
            1.2 + 82.0 * growth_mod * logistic(t, recipe.feed_start_h + 18.0, 10.0),
            1.0,
            120.0,
        )
        adaptation = logistic(t, methanol_start + 8.0, 3.0)
        methanol_accum = 0.0
        if not glycerol_phase:
            methanol_accum = 0.35 * (1.0 - adaptation) + 0.18 * bell(t, methanol_start + 5.0, 2.5)
        if recipe.anomaly_profile == "underperforming":
            methanol_accum += 0.9 * bell(t, methanol_start + 12.0, 7.0)
        product = final_product * adaptation * shifted_logistic(t, methanol_start + 28.0, 18.0)
        glycerol = bounded(28.0 * (1.0 - logistic(t, recipe.feed_start_h + 8.0, 4.0)), 0.0, 35.0)
        methanol = bounded(methanol_accum, 0.0, 2.5)
        substrate_demand = biomass * (0.018 if glycerol_phase else 0.024)
        if glycerol_phase:
            cumulative_glycerol_kg += substrate_demand * recipe.scale_l * dt / 1000.0
        else:
            cumulative_methanol_kg += substrate_demand * recipe.scale_l * dt / 1000.0
        our = (80.0 + 3.5 * biomass) * (1.0 + 0.45 * (not glycerol_phase)) * oxygen_mod
        cer = our * (0.88 if glycerol_phase else 1.08)
        do_percent = bounded(45.0 - our / 38.0 + 18.0 * (not glycerol_phase), 8.0, 95.0)
        agitation = bounded(450.0 + max(0.0, 35.0 - do_percent) * 18.0, 450.0, 1400.0)
        foam = bounded(0.08 * biomass / 90.0 + 0.12 * (not glycerol_phase), 0.0, 0.45)
        if recipe.anomaly_profile == "pathology":
            foam += 0.35 * bell(t, methanol_start + 16.0, 8.0)
        base_weight_kg += (0.0006 * biomass + 0.002 * foam) * dt
        volume_l = recipe.scale_l + (cumulative_glycerol_kg + cumulative_methanol_kg) * 0.85
        rows.append(
            {
                "Time (h)": t,
                "OD 600": biomass / 0.38,
                "Dry Cell Weight (g/L)": biomass,
                "Product Concentration (g/L)": product,
                "DO (%)": do_percent,
                "Glycerol Delivered (kg)": cumulative_glycerol_kg * operator_mod,
                "Methanol Delivered (kg)": cumulative_methanol_kg * operator_mod,
                "Feed Delivered (kg)": (cumulative_glycerol_kg + cumulative_methanol_kg),
                "CER (mmol/L*hr)": cer,
                "OUR (mmol/L*hr)": our,
                "Vessel Weight (kg)": volume_l,
                "pH": bounded(5.85 + 0.08 * (not glycerol_phase) - 0.12 * foam, 4.8, 6.4),
                "Temperature (C)": 30.0 if glycerol_phase else 25.0,
                "Agitation (RPM)": agitation,
                "Base Weight (kg)": base_weight_kg,
                "Vessel Volume (L)": volume_l,
                "Glycerol (g/L)": glycerol,
                "Methanol (g/L)": methanol,
                "Foam Proxy": foam,
                "Productivity (g/L/h)": product / t if t > 0 else 0.0,
                "Yield (%)": bounded(48.0 * productivity_mod - 7.0 * methanol, 8.0, 65.0),
            }
        )

    phases = default_phases(recipe, production_start_h=methanol_start)
    events = default_events(recipe, {"harvest": duration})
    groups = standard_groups(
        ["OD 600", "Dry Cell Weight (g/L)", "Product Concentration (g/L)"],
        [
            "DO (%)",
            "Glycerol Delivered (kg)",
            "Methanol Delivered (kg)",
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
        ["Glycerol (g/L)", "Methanol (g/L)", "Foam Proxy", "Productivity (g/L/h)", "Yield (%)"],
    )
    final = rows[-1]
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "literature_anchor": "Pichia glycerol fed-batch and methanol induction",
            "methanol_start_h": round(methanol_start, 3),
            "final_product_target_g_per_L": round(final_product, 3),
        },
        truth_metrics={
            "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
            "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
            "max_methanol_g_per_L": round(max(r["Methanol (g/L)"] for r in rows), 3),
            "max_foam_proxy": round(max(r["Foam Proxy"] for r in rows), 3),
        },
        balance={"carbon_closure_fraction": 0.0, "gas_closure_fraction": 0.0},
        phases=phases,
        events=events,
        series_groups=groups,
    )
