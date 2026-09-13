"""CHO fed-batch mAb process on the mechanistic core.

Viable cells grow on glucose, glutamine and a lumped amino-acid pool with a one-day lag,
overflow lactate during growth and consume it after the temperature shift (the lactate
switch), release ammonia from glutamine, and die faster with ammonia, osmolality and
nutrient depletion. Product is growth-decoupled (qP in pg/cell/day) and rises after the
shift to 33 C. Daily boluses of a concentrated feed give the glucose sawtooth.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.core import (
    Context,
    FeedSolution,
    Rates,
    ReactorConfig,
    State,
    fit_exponential_phase,
    independent_carbon_audit,
    label_modifier,
    monod,
    resolve_planned,
    rq_series,
    run_reactor,
)
from scripts.synth_data.organisms.parametric import (
    CleanSimulation,
    default_events,
    default_phases,
    round_rows,
    standard_groups,
)

DEFAULTS: dict[str, Any] = {
    "temperature_c": 36.5,
    "production_temperature_c": 33.0,
    "temperature_shift_h": 144.0,
    "feed_bolus_percent_per_day": 5.0,
    "ph_setpoint": 7.0,
    "do_setpoint_percent": 40.0,
    "inoculum_density": 0.5,
    "clone": "parent",
    "medium": "M1",
}
# Clone modifiers: (mu_max, qP, death sensitivity). engineering judgement
CLONES: dict[str, tuple[float, float, float]] = {
    "parent": (1.0, 1.0, 1.0),
    "A": (1.03, 1.35, 0.9),
    "B": (0.98, 1.2, 0.95),
    "C": (1.0, 1.05, 1.0),
    "D": (0.95, 0.8, 1.2),
    "E": (1.05, 0.95, 1.0),
    "F": (0.92, 0.7, 1.3),
}
# Medium modifiers: (basal glucose g/L, basal glutamine mM, amino acids g/L, qP factor).
MEDIA: dict[str, tuple[float, float, float, float]] = {
    "M1": (6.0, 4.0, 3.0, 1.0),
    "M2": (7.0, 5.0, 3.5, 1.05),
    "M3": (5.0, 4.0, 4.0, 1.1),
}
CELL_DRY_MASS_G_PER_UNIT = 0.35  # g DCW per 10^6 cells/mL. source: docs/synthetic-corpus-sources.md
GLUTAMINE_G_PER_MMOL = 0.146146
FEED = FeedSolution(
    "bolus_feed", {"glucose": 45.0, "glutamine": 6.0, "amino_acids": 60.0}, 1.08
)


@dataclass
class ChoFamily:
    """Specific-rate model for a CHO fed-batch mAb culture (VCD in 10^6 cells/mL)."""

    planned: dict[str, Any]
    mu_max_ref: float
    qp_ref_pg_per_cell_day: float
    death_sensitivity: float
    feed_start_h: float
    bolus_interval_h: float = 24.0
    next_bolus_h: float = 0.0
    bolus_count: int = 0
    product_compound: str = "protein"
    biomass_g_per_unit: float = CELL_DRY_MASS_G_PER_UNIT
    dead_species: str = "dead_cells"
    hidden_species: frozenset[str] = frozenset({"lysate"})
    species_compounds: dict[str, str] = field(
        default_factory=lambda: {"dead_cells": "biomass", "lysate": "biomass"}
    )

    def growth_temperature_factor(self, temp_c: float) -> float:
        """Return mu(T)/mu(36.5 C): ~0.3 at 33 C. source: docs/synthetic-corpus-sources.md"""
        return max(0.05, min(1.0, ((temp_c - 30.0) / 6.5) ** 1.5))

    def qp_temperature_factor(self, temp_c: float) -> float:
        """Return qP(T)/qP(36.5 C): +40 % at 33 C. source: docs/synthetic-corpus-sources.md"""
        return max(0.6, min(1.5, 1.0 + 0.12 * (36.5 - temp_c)))

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates (per 10^6 cells/mL) for the current state."""
        glc = state.species.get("glucose", 0.0)
        gln = state.species.get("glutamine", 0.0)
        aa = state.species.get("amino_acids", 0.0)
        lac = state.species.get("lactate", 0.0)
        nh4 = state.custom.get("ammonia_mm", 0.0)
        osm = self.osmolality(state)
        temp_f = self.growth_temperature_factor(state.temp_c)
        # Ammonia Ki ~8 mM, lactate ~8 g/L, osmolality above ~380 mOsm/kg. source: TODO cite
        inhibition = 1.0 / (1.0 + (nh4 / 8.0) ** 2) / (1.0 + lac / 8.0)
        inhibition /= 1.0 + ((max(osm - 300.0, 0.0)) / 110.0) ** 4
        limitation = (glc / (0.3 + glc)) * (gln / (0.02 + gln)) * (aa / (0.2 + aa))
        mu = self.mu_max_ref * temp_f * ctx.lag_factor * inhibition * limitation
        mu *= state.do_percent / (2.0 + state.do_percent)
        growth_share = mu / max(self.mu_max_ref * temp_f, 1e-9)
        # Glucose: 0.6 g per 10^6 cells/mL formed plus maintenance, lactate overflow
        # proportional to growth share (Y_lac/glc 0.6 g/g). source: TODO cite
        q_glc = mu * 0.6 + 0.0054 * glc / (0.3 + glc)
        q_lac_prod = 0.6 * q_glc * growth_share * (0.6 + 0.4 * (temp_f > 0.5))
        q_lac_cons = 0.0035 * lac / (0.5 + lac) * (1.0 - growth_share) * (glc / (1.0 + glc) + 0.3)
        q_gln = mu * 0.10 + 0.0006 * gln / (0.02 + gln)
        gln_decay = 0.003 * gln  # spontaneous degradation to ammonia, 1/h
        qp_pg = self.qp_ref_pg_per_cell_day * self.qp_temperature_factor(state.temp_c)
        qp_pg *= (aa / (0.3 + aa)) * (glc / (0.15 + glc)) * (1.0 - 0.3 * growth_share)
        q_p = qp_pg * 1e-3 / 24.0  # g/L/h per 10^6 cells/mL
        q_aa = mu * 0.25 + q_p / 0.8 + 0.0004
        death = 0.0015 + 0.010 * (nh4 / 10.0) ** 2 + 0.004 * max(osm - 350.0, 0.0) / 50.0
        death += 0.004 * (1.0 - glc / (0.2 + glc)) + 0.0015 * (state.time_h / 336.0) ** 2
        death += 0.003 * max(0.0, 1.0 - state.do_percent / 5.0)
        death *= self.death_sensitivity
        ammonia_rate = 0.7 * (q_gln * state.x + gln_decay) / GLUTAMINE_G_PER_MMOL
        ammonia_rate -= 0.02 * nh4 * mu * state.x / max(self.mu_max_ref, 1e-9)
        consumption = {
            "glucose": (q_glc + q_lac_prod) * state.x,
            "glutamine": q_gln * state.x + gln_decay,
            "amino_acids": q_aa * state.x,
            "lactate": q_lac_cons * state.x,
        }
        production = {"product": q_p * state.x, "lactate": q_lac_prod * state.x}
        proton = (q_lac_prod - q_lac_cons) * state.x / 0.090078
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            proton_mmol_per_l_h=proton,
            custom={"ammonia_mm": ammonia_rate, "ivcd": state.x / 24.0},
            saturation={"glucose": 0.3, "glutamine": 0.02, "amino_acids": 0.2, "lactate": 0.5},
        )

    def osmolality(self, state: State) -> float:
        """Return broth osmolality (mOsm/kg) from feed, base and metabolite loads."""
        return (
            295.0
            + 3.0 * state.custom.get("bolus_percent_total", 0.0)
            + 11.0 * state.species.get("lactate", 0.0)
            + 1.5 * state.custom.get("ammonia_mm", 0.0)
            + 40.0 * state.base_l / max(state.v, 1e-9)
        )

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """No continuous feeds."""
        return {}

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """Daily bolus of feed as a percent of the working volume from feed start."""
        if state.time_h + 1e-9 < self.feed_start_h or state.time_h < self.next_bolus_h - 1e-9:
            return {}
        if self.next_bolus_h == 0.0:
            self.next_bolus_h = self.feed_start_h
        self.next_bolus_h += self.bolus_interval_h
        percent = ctx.planned["feed_bolus_percent_per_day"] * ctx.calibration["feed_pump_factor"]
        state.custom["bolus_percent_total"] = state.custom.get("bolus_percent_total", 0.0) + percent
        self.bolus_count += 1
        return {FEED.name: percent / 100.0 * state.v}

    def temperature_setpoint(self, time_h: float, ctx: Context) -> float:
        """Growth temperature until the shift, then the production temperature."""
        if time_h >= ctx.planned["temperature_shift_h"]:
            return ctx.planned["production_temperature_c"]
        return ctx.planned["temperature_c"]

    def columns(self, state: State, rates: Rates, ctx: Context) -> dict[str, float]:
        """Return the CHO specific columns."""
        dead_units = state.species.get("dead_cells", 0.0) / CELL_DRY_MASS_G_PER_UNIT
        viability = 100.0 * state.x / max(state.x + dead_units, 1e-9)
        ivcd = state.custom.get("ivcd", 0.0)
        qp = state.p * 1000.0 / ivcd if ivcd > 0.05 else 0.0
        nh4 = state.custom.get("ammonia_mm", 0.0)
        consumed_g = (
            self.initial_carbon_g + state.delivered_kg.get("glucose", 0.0) * 1000.0
            + state.delivered_kg.get("amino_acids", 0.0) * 1000.0
            - (state.species.get("glucose", 0.0) + state.species.get("amino_acids", 0.0)) * state.v
        )
        return {
            "Viable Cell Density (10^6 cells/mL)": state.x,
            "Viability (%)": viability,
            "Product Concentration (g/L)": state.p,
            "Glucose Delivered (kg)": state.delivered_kg.get("glucose", 0.0),
            "Glucose (g/L)": state.species.get("glucose", 0.0),
            "Lactate (g/L)": state.species.get("lactate", 0.0),
            "Ammonia (mM)": nh4,
            "Glutamine (mM)": state.species.get("glutamine", 0.0) / GLUTAMINE_G_PER_MMOL,
            "Glutamate (mM)": 1.2 + 0.35 * nh4,
            "Amino Acids (g/L)": state.species.get("amino_acids", 0.0),
            "Osmolality (mOsm/kg)": self.osmolality(state),
            "IVCD (10^6 cell day/mL)": ivcd,
            "Cell Specific Productivity (pg/cell/day)": qp,
            "Cell Diameter (um)": 14.2 + 2.2 * (1.0 - viability / 100.0) * 4.0
            + 1.6 * (1.0 - rates.mu / max(self.mu_max_ref, 1e-9)),
            "Yield (%)": 100.0 * state.p * state.v / max(consumed_g, 1e-9),
            "Glutamine (g/L)": state.species.get("glutamine", 0.0),
            "Dead Cells (g/L)": state.species.get("dead_cells", 0.0),
            "Amino Acids Delivered (kg)": state.delivered_kg.get("amino_acids", 0.0),
            "Glutamine Delivered (kg)": state.delivered_kg.get("glutamine", 0.0),
            "Bolus Percent Total": state.custom.get("bolus_percent_total", 0.0),
        }

    initial_carbon_g: float = 0.0


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate a CHO fed-batch monoclonal-antibody process."""
    rng = np.random.default_rng(recipe.seed)
    planned = resolve_planned(recipe, DEFAULTS)
    clone_mu, clone_qp, clone_death = CLONES.get(
        planned["clone"],
        (label_modifier(planned["clone"], "cho-mu", 0.05), label_modifier(planned["clone"], "cho-qp", 0.3), 1.0),
    )
    glc0, gln0_mm, aa0, medium_qp = MEDIA.get(
        planned["medium"], (6.0, 4.0, 3.0, label_modifier(planned["medium"], "cho-qp", 0.08))
    )
    # mu_max 0.032 1/h (td 21.7 h; lit 0.58/day), qP 25 pg/cell/day (lit 14-37).
    # source: docs/synthetic-corpus-sources.md
    mu_max = 0.032 * clone_mu * float(rng.normal(1.0, 0.04))
    qp_ref = 25.0 * clone_qp * medium_qp * float(rng.normal(1.0, 0.07))
    if recipe.anomaly_profile == "underperforming":
        qp_ref *= float(rng.uniform(0.5, 0.72))
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.5))
    family = ChoFamily(
        planned=planned,
        mu_max_ref=mu_max,
        qp_ref_pg_per_cell_day=qp_ref,
        death_sensitivity=clone_death * (1.4 if recipe.anomaly_profile == "pathology" else 1.0),
        feed_start_h=feed_start,
    )
    config = ReactorConfig(
        initial_volume_l=0.7 * recipe.scale_l,
        kla_max_1_per_h=28.0 if recipe.scale_l <= 50 else 18.0,  # engineering judgement
        agitation_min_rpm=100.0 if recipe.scale_l <= 50 else 40.0,
        agitation_max_rpm=350.0 if recipe.scale_l <= 50 else 120.0,
        agitation_step_rpm=10.0 if recipe.scale_l <= 50 else 2.0,
        airflow_min_vvm=0.02,
        airflow_max_vvm=0.12,
        o2_enrichment_max_fraction=0.7,
        do_setpoint_percent=planned["do_setpoint_percent"],
        temperature_c=planned["temperature_c"],
        ph_setpoint=planned["ph_setpoint"],
        buffer_capacity_mmol_per_l_ph=18.0,
        base_molarity=2.0,  # 1 M sodium carbonate, two equivalents
        base_density_kg_per_l=1.1,
        sample_volume_l=0.005 if recipe.scale_l <= 50 else 0.05,
        acid_control=True,
        temperature_ramp_c_per_h=4.0,
        temperature_tau_h=0.5,
        ph_deadband=0.03,
        do_output_rate_per_h=0.3,
        do_floor_percent=1.0,
    )
    gln0 = gln0_mm * GLUTAMINE_G_PER_MMOL
    family.initial_carbon_g = (glc0 + aa0) * config.initial_volume_l
    result = run_reactor(
        recipe,
        family,
        config,
        {FEED.name: FEED},
        planned=planned,
        rng=rng,
        initial_species={"glucose": glc0, "glutamine": gln0, "amino_acids": aa0, "lactate": 0.1},
        initial_biomass=planned["inoculum_density"],
        initial_custom={"ammonia_mm": 0.8, "ivcd": 0.0, "bolus_percent_total": 0.0},
        lag_h=20.0,
        sampling_profile="cell_culture",
        batch_end_h=feed_start,
    )
    rows = result.rows
    final = rows[-1]
    audit = independent_carbon_audit(
        rows,
        substrate_columns={
            "Glucose (g/L)": "glucose",
            "Lactate (g/L)": "lactate",
            "Amino Acids (g/L)": "amino_acids",
            "Glutamine (g/L)": "glutamine",
            "Dead Cells (g/L)": "biomass",
        },
        delivered_columns={
            "Glucose Delivered (kg)": "glucose",
            "Amino Acids Delivered (kg)": "amino_acids",
            "Glutamine Delivered (kg)": "glutamine",
        },
        biomass_column="Viable Cell Density (10^6 cells/mL)",
        biomass_g_per_unit=CELL_DRY_MASS_G_PER_UNIT,
        product_column="Product Concentration (g/L)",
        product_compound="protein",
    )
    vcd = [r["Viable Cell Density (10^6 cells/mL)"] for r in rows]
    peak_idx = int(np.argmax(vcd))
    growth_rows = [r for r in rows if 24.0 <= r["Time (h)"] <= min(rows[peak_idx]["Time (h)"], 120.0)]
    fit = fit_exponential_phase(
        [r["Time (h)"] for r in growth_rows],
        [r["Viable Cell Density (10^6 cells/mL)"] for r in growth_rows],
        min_points=40,
    )
    lactate = [r["Lactate (g/L)"] for r in rows]
    lac_peak = int(np.argmax(lactate))
    rq = rq_series(rows)
    shift = planned["temperature_shift_h"]
    recorded = {
        **result.recorded,
        "feed_bolus_percent_per_day": round(
            rows[-1]["Bolus Percent Total"] / max(family.bolus_count, 1), 3
        ),
        "inoculum_density": round(rows[0]["Viable Cell Density (10^6 cells/mL)"], 4),
        "clone": planned["clone"],
        "medium": planned["medium"],
    }
    signatures = {
        "mu_max_fit_1_per_h": round(fit["mu_1_per_h"], 5),
        "doubling_time_h": round(fit["doubling_time_h"], 2),
        "exponential_phase_r2": round(fit["r2"], 5),
        "exponential_window_h": [round(fit["start_h"], 1), round(fit["end_h"], 1)],
        "lag_h": round(20.0 * result.calibration["lag_factor"], 2),
        "peak_vcd": round(vcd[peak_idx], 3),
        "peak_vcd_day": round(rows[peak_idx]["Time (h)"] / 24.0, 2),
        "max_lactate_g_per_L": round(lactate[lac_peak], 3),
        "lactate_switch_day": round(rows[lac_peak]["Time (h)"] / 24.0, 2),
        "final_viability_percent": round(final["Viability (%)"], 2),
        "titer_g_per_L": round(final["Product Concentration (g/L)"], 3),
        "titer_rise_after_peak_vcd_g_per_L": round(
            final["Product Concentration (g/L)"] - rows[peak_idx]["Product Concentration (g/L)"], 3
        ),
        "mean_qp_pg_per_cell_day": round(final["Cell Specific Productivity (pg/cell/day)"], 2),
        "ivcd_10e6_cell_day_per_mL": round(final["IVCD (10^6 cell day/mL)"], 2),
        "rq_mean_growth": round(float(np.mean([v for t, v in rq if t < shift])), 3) if rq else None,
        "rq_mean_production": round(float(np.mean([v for t, v in rq if t >= shift])), 3) if rq else None,
        "max_osmolality_mOsm_per_kg": round(max(r["Osmolality (mOsm/kg)"] for r in rows), 1),
        "bolus_count": family.bolus_count,
        "sample_count": len(result.sample_times_h),
    }
    truth_metrics = {
        "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
        "max_vcd_10e6_cells_per_mL": round(vcd[peak_idx], 3),
        "final_viability_percent": round(final["Viability (%)"], 3),
        "max_lactate_g_per_L": round(lactate[lac_peak], 3),
        "max_osmolality_mOsm_per_kg": round(max(r["Osmolality (mOsm/kg)"] for r in rows), 3),
        "max_ammonia_mM": round(max(r["Ammonia (mM)"] for r in rows), 3),
    }
    offline = ["Viable Cell Density (10^6 cells/mL)", "Viability (%)", "Product Concentration (g/L)"]
    process = [
        "DO (%)", "Feed Delivered (kg)", "CER (mmol/L*hr)", "OUR (mmol/L*hr)", "O2 (%)", "CO2 (%)",
        "Vessel Weight (kg)", "pH", "Temperature (C)", "Agitation (RPM)", "Base Weight (kg)",
        "Vessel Volume (L)",
    ]
    assay = [
        "Glucose (g/L)", "Lactate (g/L)", "Ammonia (mM)", "Glutamine (mM)", "Glutamate (mM)",
        "Osmolality (mOsm/kg)", "IVCD (10^6 cell day/mL)",
        "Cell Specific Productivity (pg/cell/day)", "Cell Diameter (um)", "Yield (%)",
    ]
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "mu_max_1_per_h": round(mu_max, 5),
            "qp_ref_pg_per_cell_day": round(qp_ref, 3),
            "cell_dry_mass_g_per_1e6_cells_per_mL": CELL_DRY_MASS_G_PER_UNIT,
            "feed_start_h": round(feed_start, 3),
            "clone_modifiers": [clone_mu, clone_qp, clone_death],
            "medium_modifiers": [glc0, gln0_mm, aa0, medium_qp],
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={**result.balance, "independent_carbon_audit": {k: round(v, 6) for k, v in audit.items()}},
        phases=default_phases(recipe, production_start_h=shift),
        events=default_events(recipe, {"harvest": recipe.duration_h}),
        series_groups=standard_groups(offline, process, assay),
        sample_times_h=result.sample_times_h,
        planned_conditions=planned,
        recorded_conditions=recorded,
        signatures=signatures,
        assay_plan={
            "Product Concentration (g/L)": {"from_h": 48.0},
            "Cell Specific Productivity (pg/cell/day)": {"from_h": 48.0},
            "Yield (%)": {"from_h": 48.0},
        },
    )
