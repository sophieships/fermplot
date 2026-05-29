"""Penicillium penicillin-inspired long batch simulator."""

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
    """Simulate long penicillin-style batches with golden-batch deviations."""
    productivity_mod, growth_mod, oxygen_mod, operator_mod = process_noise(recipe)
    duration = recipe.duration_h or 220.0
    dt = recipe.dt_h or 0.2
    target_penicillin = bounded(24.0 * productivity_mod, 8.0, 32.0)
    rows: list[dict[str, float]] = []
    feed_kg = 0.0
    base_kg = 0.0

    for idx in range(int(duration / dt) + 1):
        t = idx * dt
        growth_phase = logistic(t, 36.0, 14.0)
        lysis = logistic(t, 178.0, 20.0)
        biomass = bounded(0.25 + 34.0 * growth_mod * growth_phase * (1.0 - 0.22 * lysis), 0.2, 45.0)
        penicillin = target_penicillin * shifted_logistic(t, 116.0, 32.0) * (1.0 - 0.08 * lysis)
        if recipe.anomaly_profile == "underperforming":
            penicillin *= 0.58 + 0.16 * bell(t, 150.0, 35.0)
        substrate = bounded(48.0 - 0.22 * t + 4.0 * bell(t, 80.0, 24.0), 0.2, 55.0)
        lactose = bounded(32.0 - 0.14 * t, 0.2, 34.0)
        ammonium = bounded(4.5 - 2.8 * logistic(t, 70.0, 20.0) + 0.7 * lysis, 0.2, 6.0)
        feed_kg += max(0.0, 0.006 * biomass * dt / 1000.0 * recipe.scale_l)
        viscosity = bounded(1.0 + 0.09 * biomass + 0.018 * penicillin, 1.0, 7.5)
        our = 18.0 + 5.0 * biomass * oxygen_mod
        cer = our * (0.88 + 0.08 * lysis)
        do_percent = bounded(
            55.0 - our / 15.0 - 2.0 * viscosity + 18.0 * logistic(t, 130.0, 20.0),
            8.0,
            85.0,
        )
        agitation = bounded(
            260.0 + max(0.0, 36.0 - do_percent) * 17.0 + viscosity * 12.0,
            250.0,
            1100.0,
        )
        base_kg += (0.0005 * biomass + 0.0002 * penicillin) * dt
        volume_l = recipe.scale_l + feed_kg * 0.9
        rows.append(
            {
                "Time (h)": t,
                "Dry Cell Weight (g/L)": biomass,
                "Product Concentration (g/L)": bounded(penicillin, 0.0, 40.0),
                "Penicillin (g/L)": bounded(penicillin, 0.0, 40.0),
                "DO (%)": do_percent,
                "Feed Delivered (kg)": feed_kg * operator_mod,
                "Glucose Delivered (kg)": feed_kg * operator_mod,
                "CER (mmol/L*hr)": cer,
                "OUR (mmol/L*hr)": our,
                "Vessel Weight (kg)": volume_l,
                "pH": bounded(6.55 - 0.05 * logistic(t, 80.0, 25.0) + 0.07 * lysis, 6.1, 6.9),
                "Temperature (C)": 25.0,
                "Agitation (RPM)": agitation,
                "Base Weight (kg)": base_kg,
                "Vessel Volume (L)": volume_l,
                "Glucose (g/L)": substrate,
                "Lactose (g/L)": lactose,
                "Ammonia (mM)": ammonium,
                "Broth Viscosity (cP)": viscosity,
                "Productivity (g/L/h)": penicillin / t if t > 0 else 0.0,
                "Yield (%)": bounded(30.0 * productivity_mod - 0.25 * viscosity, 8.0, 42.0),
            }
        )

    phases = default_phases(recipe, production_start_h=recipe.feed_start_h)
    events = default_events(recipe, {"harvest": duration})
    groups = standard_groups(
        ["Dry Cell Weight (g/L)", "Product Concentration (g/L)", "Penicillin (g/L)"],
        [
            "DO (%)",
            "Feed Delivered (kg)",
            "Glucose Delivered (kg)",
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
            "Lactose (g/L)",
            "Ammonia (mM)",
            "Broth Viscosity (cP)",
            "Productivity (g/L/h)",
            "Yield (%)",
        ],
    )
    final = rows[-1]
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "literature_anchor": "IndPenSim-inspired long penicillin batch",
            "target_penicillin_g_per_L": round(target_penicillin, 3),
        },
        truth_metrics={
            "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
            "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
            "max_viscosity_cP": round(max(r["Broth Viscosity (cP)"] for r in rows), 3),
        },
        balance={"carbon_closure_fraction": 0.0, "gas_closure_fraction": 0.0},
        phases=phases,
        events=events,
        series_groups=groups,
    )
