"""CHO fed-batch mAb process simulator."""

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
    """Simulate a CHO fed-batch monoclonal-antibody process."""
    productivity_mod, growth_mod, oxygen_mod, operator_mod = process_noise(recipe)
    duration = recipe.duration_h or 336.0
    dt = recipe.dt_h or 0.25
    peak_day = 8.5 * growth_mod
    final_titer_g_l = bounded(3.2 * productivity_mod * (recipe.scale_l / 2.0) ** 0.02, 0.6, 6.2)
    rows: list[dict[str, float]] = []
    ivcd = 0.0
    previous_vcd = 0.45

    for idx in range(int(duration / dt) + 1):
        t = idx * dt
        day = t / 24.0
        growth = logistic(day, 3.6, 1.25)
        decline = logistic(day, peak_day + 2.8, 1.6)
        vcd = bounded(0.45 + 17.5 * growth_mod * growth * (1.0 - 0.65 * decline), 0.15, 24.0)
        if recipe.anomaly_profile == "underperforming" and day > 5.0:
            vcd *= bounded(1.0 - 0.055 * (day - 5.0), 0.35, 1.0)
        viability = bounded(98.0 - 18.0 * decline - 4.0 * bell(day, 12.0, 2.0), 62.0, 99.5)
        if recipe.anomaly_profile == "pathology":
            viability = bounded(viability - 10.0 * logistic(day, 7.5, 0.8), 55.0, 99.5)
        ivcd += ((previous_vcd + vcd) / 2.0) * dt / 24.0
        previous_vcd = vcd

        feed_pulses = max(0, int(day - 2.9))
        glucose = bounded(5.0 + 2.2 * feed_pulses - 0.95 * day * growth_mod, 0.4, 10.0)
        lactate_peak = 3.6 * bell(day, 3.6, 1.9)
        lactate = bounded(
            lactate_peak
            + 1.6 * logistic(day, 11.0, 2.0)
            - 1.8 * logistic(day, 6.0, 1.2),
            0.0,
            6.5,
        )
        if recipe.anomaly_profile == "underperforming":
            lactate += 2.1 * logistic(day, 6.0, 1.0)
            glucose += 1.5 * logistic(day, 6.0, 1.0)
        ammonia = bounded(1.0 + 5.5 * logistic(day, 5.8, 2.0), 0.3, 9.5)
        glutamine = bounded(
            4.0 - 2.5 * logistic(day, 5.0, 1.8) + 1.2 * logistic(day, 9.0, 1.8),
            0.2,
            6.0,
        )
        glutamate = bounded(1.5 + 2.8 * logistic(day, 3.0, 1.4), 0.2, 6.0)
        osmolality = bounded(305.0 + 4.2 * day + 6.0 * lactate + 3.5 * ammonia, 290.0, 430.0)
        titer = final_titer_g_l * shifted_logistic(day, 8.2, 2.4)
        qp = 0.0 if ivcd <= 0 else titer * 1000.0 / max(ivcd, 1e-9)
        our = 3.0 + 9.0 * vcd / 20.0 * oxygen_mod
        cer = our * (0.85 + 0.12 * lactate / 5.0)
        do_percent = bounded(70.0 - our * 1.25 + 12.0 * logistic(day, 2.0, 0.7), 25.0, 95.0)
        agitation = bounded(160.0 + max(0.0, 55.0 - do_percent) * 8.0, 120.0, 520.0)
        base = 0.015 * day + 0.006 * lactate
        volume_l = recipe.scale_l * (1.0 + 0.035 * min(max(day - 3.0, 0.0), 10.0))
        rows.append(
            {
                "Time (h)": t,
                "Viable Cell Density (10^6 cells/mL)": vcd,
                "Viability (%)": viability,
                "Product Concentration (g/L)": titer,
                "DO (%)": do_percent,
                "Feed Delivered (kg)": max(0.0, (volume_l - recipe.scale_l) * operator_mod),
                "Glucose Delivered (kg)": max(0.0, feed_pulses * recipe.scale_l * 0.004),
                "CER (mmol/L*hr)": cer,
                "OUR (mmol/L*hr)": our,
                "Vessel Weight (kg)": volume_l,
                "pH": bounded(7.05 - 0.02 * lactate + 0.015 * operator_mod, 6.75, 7.25),
                "Temperature (C)": 36.5,
                "Agitation (RPM)": agitation,
                "Base Weight (kg)": base,
                "Vessel Volume (L)": volume_l,
                "Glucose (g/L)": glucose,
                "Lactate (g/L)": lactate,
                "Ammonia (mM)": ammonia,
                "Glutamine (mM)": glutamine,
                "Glutamate (mM)": glutamate,
                "Osmolality (mOsm/kg)": osmolality,
                "IVCD (10^6 cell day/mL)": ivcd,
                "Cell Specific Productivity (pg/cell/day)": qp,
                "Cell Diameter (um)": bounded(14.5 + 2.5 * logistic(day, 7.0, 2.0), 13.0, 20.0),
                "Yield (%)": bounded(62.0 + 8.0 * productivity_mod - 1.6 * lactate, 25.0, 82.0),
            }
        )

    phases = default_phases(recipe, production_start_h=recipe.feed_start_h)
    events = default_events(recipe, {"harvest": duration})
    groups = standard_groups(
        ["Viable Cell Density (10^6 cells/mL)", "Viability (%)", "Product Concentration (g/L)"],
        [
            "DO (%)",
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
            "Lactate (g/L)",
            "Ammonia (mM)",
            "Glutamine (mM)",
            "Glutamate (mM)",
            "Osmolality (mOsm/kg)",
            "IVCD (10^6 cell day/mL)",
            "Cell Specific Productivity (pg/cell/day)",
            "Cell Diameter (um)",
            "Yield (%)",
        ],
    )
    final = rows[-1]
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "literature_anchor": "CHO fed-batch lactate switch and ammonia stress",
            "peak_day": round(peak_day, 3),
            "final_titer_target_g_per_L": round(final_titer_g_l, 3),
        },
        truth_metrics={
            "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
            "max_vcd_10e6_cells_per_mL": round(
                max(r["Viable Cell Density (10^6 cells/mL)"] for r in rows),
                3,
            ),
            "final_viability_percent": round(final["Viability (%)"], 3),
            "max_lactate_g_per_L": round(max(r["Lactate (g/L)"] for r in rows), 3),
            "max_osmolality_mOsm_per_kg": round(max(r["Osmolality (mOsm/kg)"] for r in rows), 3),
        },
        balance={"carbon_closure_fraction": 0.0, "gas_closure_fraction": 0.0},
        phases=phases,
        events=events,
        series_groups=groups,
    )
