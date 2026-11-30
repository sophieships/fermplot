"""CHO fed-batch mAb process on the mechanistic core.

Viable cells grow on glucose, glutamine and a lumped amino-acid pool after most of a day of
lag, overflow lactate while they are growing and consume it once the temperature shift stops
growth (the lactate switch), release ammonia from glutamine, and die faster with ammonia,
osmolality, nutrient depletion and age. Dead cells lyse into a debris pool, so viability is a
balance rather than a running total of every cell that ever died. Product is growth-decoupled
(qP in pg/cell/day) and its rate rises after the shift to 33 C, which is why titer keeps
climbing after the VCD peak. A daily nutrient bolus plus a glucose shot trimmed to setpoint
three times a day gives the glucose sawtooth and the osmolality staircase.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.chemistry import COMPOUNDS
from scripts.synth_data.organisms.core import (
    Context,
    FeedSolution,
    Rates,
    ReactorConfig,
    State,
    biomass_yields,
    clean_trajectory_carbon_audit,
    fit_exponential_phase,
    label_modifier,
    reporting_grid_rows,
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
AMMONIA_G_PER_MMOL = COMPOUNDS["ammonia"].molar_mass_g_per_mol / 1000.0
# Concentrated bolus feed. Glucose is sized so a 5 %/day bolus roughly matches consumption at
# peak cell density, which is what makes the daily sawtooth sit in the operating band, and the
# amino-acid pool is sized so it does not accumulate over the run.
# source: docs/synthetic-corpus-sources.md §2 (glucose held 1-6 g/L with a 5 g/L setpoint;
# daily feed 3.1-5 % of initial volume); the stock concentrations are engineering judgement.
FEED = FeedSolution("bolus_feed", {"glucose": 12.0, "glutamine": 9.0, "amino_acids": 30.0}, 1.08)
# Glucose is trimmed back to a setpoint at each daily feed, the way a bolus process is run in
# practice; that is what gives the sawtooth its tight troughs while the teeth grow with cell
# mass. source: docs/synthetic-corpus-sources.md §2 (glucose maintained 1-6 g/L, floor >= 3,
# 5 g/L setpoint); the shot concentration is engineering judgement.
GLUCOSE_SHOT = FeedSolution("glucose_shot", {"glucose": 400.0}, 1.15)
GLUCOSE_SETPOINT_G_PER_L = 5.5
GLUCOSE_TRIM_INTERVAL_H = 8.0
# mu_max 0.036 1/h; with the nutrient, inhibition and DO factors the realised exponential rate
# is 0.026-0.028 1/h (0.63-0.67 1/day, doubling 25-27 h).
# source: docs/synthetic-corpus-sources.md §2 (Ben Yahia 2017: 0.58 +- 0.09 1/day; Walther
# 2025: 0.52-0.72 1/day, doubling 23-32 h)
MU_MAX_1_PER_H = 0.040
# The reference clone is a high producer: with the amino-acid, glucose and growth-share
# factors the realised mean is ~26 pg/cell/day over the run.
# source: docs/synthetic-corpus-sources.md §2 (qP ~24 pg/cell/day conventional fed-batch,
# 26-37 intensified, 60.5 on a high-performing host)
QP_REF_PG_PER_CELL_DAY = 48.0
# Roughly one day of lag from a 0.5e6 seed.
# source: docs/synthetic-corpus-sources.md §2 (trajectory signature)
LAG_H = 16.0
# Inhibition constants. Ammonium above ~5 mM inhibits growth and 30 mM sharply reduces VCD;
# osmolality above ~380-400 mOsm/kg is the high-feed penalty. Lactate at the 2-3 g/L this
# process reaches is only mildly inhibitory, so its Ki sits well above the peak.
# source: docs/synthetic-corpus-sources.md §2 (Xing 2008 / Lao & Toth 1997 via Xu 2023 for
# ammonium; Alhuthali 2021 and Xu 2023 for the 300-450 mOsm/kg process range)
AMMONIA_KI_MM = 8.0
LACTATE_KI_G_PER_L = 20.0
OSMOLALITY_THRESHOLD = 350.0
OSMOLALITY_KI = 95.0
# Osmolality ratchets up in steps with each bolus and with the base and metabolite load.
# source: docs/synthetic-corpus-sources.md §2 (320 start; 343-348 low feed, 379-419 high feed
# at harvest; process range 300-450); the split between the terms is engineering judgement.
OSMOLALITY_BASE_MOSM = 310.0
OSMOLALITY_PER_BOLUS_PERCENT = 1.25
OSMOLALITY_PER_LACTATE = 4.0
OSMOLALITY_PER_AMMONIA_MM = 1.2
OSMOLALITY_PER_BASE_L_PER_L = 40.0
# Nitrogen released as ammonium per glutamine consumed: most glutamine nitrogen ends up in
# protein, and the measured peak in a well-fed process is only a few mM.
# source: docs/synthetic-corpus-sources.md §2 (Saeki 2024: 3.8 mM peak); the yield is
# engineering judgement chosen to land in that band.
AMMONIA_YIELD_PER_GLUTAMINE = 0.85
# Death and lysis. Viability holds above 95 % through the VCD peak, plateaus, then breaks and
# falls to 55-80 % by day 14; dead cells lyse over a few days, which is why a viability trace
# does not simply mirror cumulative death.
# source: docs/synthetic-corpus-sources.md §2 (viability 57-82 % at day 17, ~85 % at day 12;
# harvest criterion viability < 70 %); the rate constants are engineering judgement.
DEATH_BASE_1_PER_H = 0.0006
DEATH_AGE_GAIN_1_PER_H = 0.0055
DEATH_AGE_EXPONENT = 2.0
DEATH_REFERENCE_H = 336.0
LYSIS_1_PER_H = 0.015
# A pool this small is numerically empty (0.01 mg/L is far under any assay LOQ). Emitting an
# uptake rate against it makes the shared implicit substrate step cancel to zero and stalls
# the whole step, which shows up as a one-step DO spike. engineering judgement.
SPECIES_FLOOR_G_PER_L = 1e-5
# Maintenance glucose per 10^6 cells/mL per hour, set so the derived OUR lands near the
# measured specific oxygen uptake rate rather than above it.
# source: docs/synthetic-corpus-sources.md §2 (Goudar et al. 2011: qO2 5.14-5.77 pmol/cell/day,
# RQ 0.98-1.14); the split between growth and maintenance demand is engineering judgement.
MAINTENANCE_GLUCOSE_G_PER_UNIT_H = 0.0032


def _last_bolus_h(harvest_h: float, bolus_interval_h: float) -> float:
    """Return the latest time a nutrient bolus may go in.

    The last daily feed goes in at least half an interval before harvest (day 13 of a day-14
    harvest), so a late bolus never dilutes the harvest titer, and the feed-start jitter of a
    few hours cannot add or drop a bolus: every run of a program gets the same number.
    source: docs/synthetic-corpus-sources.md §2 (daily bolus volume); the half-interval
    cutoff is engineering judgement.
    """
    return harvest_h - bolus_interval_h / 2.0


@dataclass
class ChoFamily:
    """Specific-rate model for a CHO fed-batch mAb culture (VCD in 10^6 cells/mL)."""

    planned: dict[str, Any]
    mu_max_ref: float
    qp_ref_pg_per_cell_day: float
    death_sensitivity: float
    feed_start_h: float
    bolus_interval_h: float = 24.0
    feed_start_volume_l: float | None = None
    next_bolus_h: float = 0.0
    next_glucose_h: float = 0.0
    bolus_count: int = 0
    product_compound: str = "protein"
    biomass_g_per_unit: float = CELL_DRY_MASS_G_PER_UNIT
    biomass_amount_unit: str = "10e9_cells"
    dead_species: str = "dead_cells"
    hidden_species: frozenset[str] = frozenset({"lysate"})
    species_compounds: dict[str, str] = field(
        default_factory=lambda: {"dead_cells": "biomass", "lysate": "biomass"}
    )

    def growth_temperature_factor(self, temp_c: float) -> float:
        """Return mu(T)/mu(36.5 C): ~0.17 at 33 C, so growth arrests within a day of the shift.

        source: docs/synthetic-corpus-sources.md §2 (trajectory signature: "growth arrests
        within a day" of the step to 31-33 C). Xu J et al. 2019 measure mu_max at ~39 % of its
        36.5 C value at a constant 32 C; the steeper curve here is the shift response of a
        dense, fed culture rather than a steady-state mu_max, and is engineering judgement.
        """
        return max(0.02, min(1.0, ((temp_c - 31.0) / 5.5) ** 2.2))

    def qp_temperature_factor(self, temp_c: float) -> float:
        """Return qP(T)/qP(36.5 C): +40 % at 33 C.

        source: docs/synthetic-corpus-sources.md §2 (Zhu et al. 2023: titer +48 % / +28 % on a
        37 -> 33 C shift; Xu J et al. 2019: productivity constant +30 % over 32-36.5 C)
        """
        return max(0.6, min(1.5, 1.0 + 0.12 * (36.5 - temp_c)))

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates (per 10^6 cells/mL) for the current state."""
        glc = state.species.get("glucose", 0.0)
        gln = state.species.get("glutamine", 0.0)
        aa = state.species.get("amino_acids", 0.0)
        lac = state.species.get("lactate", 0.0)
        nh4 = state.custom.get("ammonia_mm", 0.0)
        dead = state.species.get("dead_cells", 0.0)
        osm = self.osmolality(state)
        temp_f = self.growth_temperature_factor(state.temp_c)
        inhibition = 1.0 / (1.0 + (nh4 / AMMONIA_KI_MM) ** 2) / (1.0 + lac / LACTATE_KI_G_PER_L)
        inhibition /= 1.0 + (max(osm - OSMOLALITY_THRESHOLD, 0.0) / OSMOLALITY_KI) ** 4
        limitation = (glc / (0.3 + glc)) * (gln / (0.02 + gln)) * (aa / (0.2 + aa))
        mu = self.mu_max_ref * temp_f * ctx.lag_factor * inhibition * limitation
        mu *= state.do_percent / (2.0 + state.do_percent)
        growth_share = mu / max(self.mu_max_ref * temp_f, 1e-9)
        # Glucose: 0.6 g per 10^6 cells/mL formed plus maintenance; lactate overflow follows
        # the growth share and stops when growth does, which is the lactate switch.
        # source: docs/synthetic-corpus-sources.md §2 (Brunner et al. 2017: control cultures
        # start consuming lactate around day 5, after the temperature shift); the yields are
        # engineering judgement.
        q_glc = mu * 0.6 + MAINTENANCE_GLUCOSE_G_PER_UNIT_H * glc / (0.3 + glc)
        q_lac_prod = 0.6 * q_glc * growth_share * (0.6 + 0.4 * (temp_f > 0.5))
        q_lac_cons = 0.0055 * lac / (0.5 + lac) * (1.0 - growth_share) * (glc / (1.0 + glc) + 0.3)
        q_gln = mu * 0.06 + 0.0004 * gln / (0.02 + gln)
        gln_decay = 0.002 * gln  # spontaneous degradation to ammonia, 1/h
        qp_pg = self.qp_ref_pg_per_cell_day * self.qp_temperature_factor(state.temp_c)
        qp_pg *= (aa / (0.3 + aa)) * (glc / (0.15 + glc)) * (1.0 - 0.3 * growth_share)
        q_p = qp_pg * 1e-3 / 24.0  # g/L/h per 10^6 cells/mL
        q_aa = mu * 0.25 + q_p / 0.8 + 0.0004
        age = (state.time_h / DEATH_REFERENCE_H) ** DEATH_AGE_EXPONENT
        death = DEATH_BASE_1_PER_H + DEATH_AGE_GAIN_1_PER_H * age
        death += 0.010 * (nh4 / 10.0) ** 2
        death += 0.004 * max(osm - 380.0, 0.0) / 50.0
        death += 0.004 * (1.0 - glc / (0.2 + glc))
        death += 0.003 * max(0.0, 1.0 - state.do_percent / 5.0)
        death *= self.death_sensitivity
        ammonia_formed = (
            AMMONIA_YIELD_PER_GLUTAMINE * (q_gln * state.x + gln_decay) / GLUTAMINE_G_PER_MMOL
        )
        ammonia_assimilated = 0.02 * nh4 * mu * state.x / max(self.mu_max_ref, 1e-9)
        ammonia_rate = ammonia_formed
        ammonia_rate -= ammonia_assimilated
        consumption = {
            "glucose": (q_glc + q_lac_prod) * state.x,
            "glutamine": q_gln * state.x + gln_decay,
            "amino_acids": q_aa * state.x,
            "lactate": q_lac_cons * state.x,
        }
        # Dead cells lyse into a hidden debris pool, so viability is a balance of dying and
        # lysing rather than a running total of every cell that ever died.
        if dead > 1e-6:
            consumption["dead_cells"] = LYSIS_1_PER_H * dead
        production = {
            "product": q_p * state.x,
            "lactate": q_lac_prod * state.x,
            "lysate": LYSIS_1_PER_H * dead if dead > 1e-6 else 0.0,
        }
        consumption = {
            name: rate
            for name, rate in consumption.items()
            if rate > 0.0 and state.species.get(name, 0.0) > SPECIES_FLOOR_G_PER_L
        }
        proton = (q_lac_prod - q_lac_cons) * state.x / 0.090078
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            proton_mmol_per_l_h=proton,
            custom={
                "ammonia_mm": ammonia_rate,
                "ivcd": state.x / 24.0,
                "ammonia_formed_g": ammonia_formed * state.v * AMMONIA_G_PER_MMOL,
                "ammonia_consumed_g": ammonia_assimilated * state.v * AMMONIA_G_PER_MMOL,
            },
        )

    def ledger_pools(self, state: State) -> dict[str, float]:
        """Return the ammonia pool in g/L, integrated as a concentration."""
        return {"ammonia": state.custom.get("ammonia_mm", 0.0) * AMMONIA_G_PER_MMOL}

    def ledger_flows(self, state: State) -> dict[str, dict[str, float]]:
        """Return the ammonia formed from glutamine and assimilated by growth, in grams."""
        return {
            "ammonia": {
                "formed": state.custom.get("ammonia_formed_g", 0.0),
                "consumed": state.custom.get("ammonia_consumed_g", 0.0),
            }
        }

    def osmolality(self, state: State) -> float:
        """Return broth osmolality (mOsm/kg) from feed, base and metabolite loads."""
        return (
            OSMOLALITY_BASE_MOSM
            + OSMOLALITY_PER_BOLUS_PERCENT * state.custom.get("bolus_percent_total", 0.0)
            + OSMOLALITY_PER_LACTATE * state.species.get("lactate", 0.0)
            + OSMOLALITY_PER_AMMONIA_MM * state.custom.get("ammonia_mm", 0.0)
            + OSMOLALITY_PER_BASE_L_PER_L * state.base_l / max(state.v, 1e-9)
        )

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """No continuous feeds."""
        return {}

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """Daily nutrient bolus plus a glucose shot that trims glucose back to setpoint."""
        if state.time_h + 1e-9 < self.feed_start_h:
            return {}
        if self.next_bolus_h == 0.0:
            self.feed_start_volume_l = state.v
            self.next_bolus_h = self.feed_start_h
            self.next_glucose_h = self.feed_start_h
        if (
            state.time_h < self.next_bolus_h - 1e-9
            or self.next_bolus_h
            > _last_bolus_h(ctx.recipe.duration_h, self.bolus_interval_h) + 1e-9
        ):
            # Glucose is trimmed three times a day even though nutrients go in once.
            if state.time_h >= self.next_glucose_h - 1e-9:
                self.next_glucose_h += GLUCOSE_TRIM_INTERVAL_H
                return {GLUCOSE_SHOT.name: self._glucose_shot_l(state, 0.0)}
            return {}
        self.next_bolus_h += self.bolus_interval_h
        self.next_glucose_h = state.time_h + GLUCOSE_TRIM_INTERVAL_H
        percent = ctx.planned["feed_bolus_percent_per_day"] * ctx.calibration["feed_pump_factor"]
        state.custom["bolus_percent_total"] = state.custom.get("bolus_percent_total", 0.0) + percent
        self.bolus_count += 1
        assert self.feed_start_volume_l is not None
        bolus_l = percent / 100.0 * self.feed_start_volume_l
        return {FEED.name: bolus_l, GLUCOSE_SHOT.name: self._glucose_shot_l(state, bolus_l)}

    def _glucose_shot_l(self, state: State, bolus_l: float) -> float:
        """Return the glucose shot volume that trims glucose back to its setpoint."""
        deficit_g = max(
            0.0,
            GLUCOSE_SETPOINT_G_PER_L * (state.v + bolus_l)
            - state.species.get("glucose", 0.0) * state.v
            - FEED.composition["glucose"] * bolus_l,
        )
        return deficit_g / (GLUCOSE_SHOT.composition["glucose"] - GLUCOSE_SETPOINT_G_PER_L)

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
            self.initial_carbon_g
            + state.delivered_kg.get("glucose", 0.0) * 1000.0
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
            "Cell Diameter (um)": 14.2
            + 2.2 * (1.0 - viability / 100.0) * 4.0
            + 1.6 * (1.0 - rates.mu / max(self.mu_max_ref, 1e-9)),
            "Yield (%)": 100.0 * state.p * state.v / max(consumed_g, 1e-9),
            "Glutamine (g/L)": state.species.get("glutamine", 0.0),
            "Dead Cells (g/L)": state.species.get("dead_cells", 0.0),
            "Amino Acids Delivered (kg)": state.delivered_kg.get("amino_acids", 0.0),
            "Glutamine Delivered (kg)": state.delivered_kg.get("glutamine", 0.0),
            "Bolus Percent Total": state.custom.get("bolus_percent_total", 0.0),
        }

    initial_carbon_g: float = 0.0


def _rq_mean(
    rq: list[tuple[float, float]],
    *,
    start_h: float = 0.0,
    end_h: float = float("inf"),
) -> float | None:
    """Return the mean respiratory quotient over a time window, or None if it is empty."""
    values = [value for time_h, value in rq if start_h <= time_h < end_h]
    return round(float(np.mean(values)), 3) if values else None


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate a CHO fed-batch monoclonal-antibody process."""
    rng = np.random.default_rng(recipe.seed)
    planned = resolve_planned(recipe, DEFAULTS)
    clone_mu, clone_qp, clone_death = CLONES.get(
        planned["clone"],
        (
            label_modifier(planned["clone"], "cho-mu", 0.05),
            label_modifier(planned["clone"], "cho-qp", 0.3),
            1.0,
        ),
    )
    glc0, gln0_mm, aa0, medium_qp = MEDIA.get(
        planned["medium"], (6.0, 4.0, 3.0, label_modifier(planned["medium"], "cho-qp", 0.08))
    )
    # process_development runs carry twice the normal spread plus one deliberate deviation
    # (the temperature shift lands a day late); underperforming runs lose qP and die earlier,
    # so both titer and final viability fall for a physical reason.
    spread = 2.0 if recipe.anomaly_profile == "process_development" else 1.0
    mu_max = MU_MAX_1_PER_H * clone_mu * float(rng.normal(1.0, 0.015 * spread))
    qp_ref = QP_REF_PG_PER_CELL_DAY * clone_qp * medium_qp * float(rng.normal(1.0, 0.025 * spread))
    death_factor = clone_death
    if recipe.anomaly_profile == "underperforming":
        qp_ref *= float(rng.uniform(0.60, 0.78))
        death_factor *= float(rng.uniform(1.35, 1.75))
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.5 * spread))
    planned_shift_h = planned["temperature_shift_h"]
    if recipe.anomaly_profile == "process_development":
        planned["temperature_shift_h"] = planned["temperature_shift_h"] + 24.0
    family = ChoFamily(
        planned=planned,
        mu_max_ref=mu_max,
        qp_ref_pg_per_cell_day=qp_ref,
        death_sensitivity=death_factor,
        feed_start_h=feed_start,
    )
    config = ReactorConfig(
        vessel_capacity_l=recipe.scale_l,
        initial_volume_l=0.5 * recipe.scale_l,
        # kLa well above the ~5 mmol/L/h peak OUR so the DO cascade controls instead of
        # saturating; cell-culture vessels are sparged gently and enrich with O2 on demand.
        # engineering judgement (no opened source in §2 tabulates cell-culture kLa).
        kla_max_1_per_h=80.0 if recipe.scale_l <= 50 else 70.0,
        agitation_min_rpm=175.0 if recipe.scale_l <= 50 else 60.0,
        agitation_max_rpm=350.0 if recipe.scale_l <= 50 else 120.0,
        agitation_step_rpm=10.0 if recipe.scale_l <= 50 else 2.0,
        # Sparge rate set so off-gas CO2 stays in the 0.5-5 % band instead of piling up in a
        # nearly stagnant headspace. engineering judgement.
        airflow_min_vvm=0.15,
        airflow_max_vvm=0.35,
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
        # Retain transfer through nutrient depletion before the next daily bolus.
        do_output_rate_per_h=0.08,
        do_output_down_rate_per_h=0.003,
        do_floor_percent=1.0,
    )
    gln0 = gln0_mm * GLUTAMINE_G_PER_MMOL
    family.initial_carbon_g = (glc0 + aa0) * config.initial_volume_l
    last_bolus_h = _last_bolus_h(recipe.duration_h, family.bolus_interval_h)
    nutrient_times = []
    nutrient_h = feed_start
    while nutrient_h <= last_bolus_h + 1e-9:
        nutrient_times.append(nutrient_h)
        nutrient_h += family.bolus_interval_h
    bolus_boundaries = []
    # Glucose trims run on from the last nutrient bolus (or from feed start) to harvest.
    anchors = nutrient_times or [feed_start]
    for index, anchor_h in enumerate(anchors):
        bolus_boundaries.append(anchor_h)
        end_h = anchors[index + 1] if index + 1 < len(anchors) else recipe.duration_h
        glucose_h = anchor_h + GLUCOSE_TRIM_INTERVAL_H
        while glucose_h < end_h:
            bolus_boundaries.append(glucose_h)
            glucose_h += GLUCOSE_TRIM_INTERVAL_H
    result = run_reactor(
        recipe,
        family,
        config,
        {FEED.name: FEED, GLUCOSE_SHOT.name: GLUCOSE_SHOT},
        planned=planned,
        rng=rng,
        initial_species={"glucose": glc0, "glutamine": gln0, "amino_acids": aa0, "lactate": 0.1},
        initial_biomass=planned["inoculum_density"],
        initial_custom={"ammonia_mm": 0.8, "ivcd": 0.0, "bolus_percent_total": 0.0},
        lag_h=LAG_H,
        sampling_profile="cell_culture",
        batch_end_h=feed_start,
        event_times_h=tuple(bolus_boundaries) + (planned["temperature_shift_h"],),
    )
    rows = result.rows
    final = rows[-1]
    audit = clean_trajectory_carbon_audit(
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
    growth_end_h = min(rows[peak_idx]["Time (h)"], 120.0)
    growth_rows = [
        r for r in reporting_grid_rows(rows, recipe.dt_h) if 24.0 <= r["Time (h)"] <= growth_end_h
    ]
    fit = fit_exponential_phase(
        [r["Time (h)"] for r in growth_rows],
        [r["Viable Cell Density (10^6 cells/mL)"] for r in growth_rows],
        min_points=40,
    )
    lactate = [r["Lactate (g/L)"] for r in rows]
    lac_peak = int(np.argmax(lactate))
    rq = rq_series(rows)
    shift = planned["temperature_shift_h"]
    # The core averages DO from 2 h; a cell culture only loads the cascade once it has grown,
    # so the achieved DO setpoint is the mean over the fed phase.
    controlled_do = [r["DO (%)"] for r in rows if r["Time (h)"] >= feed_start]
    recorded = {
        **result.recorded,
        "do_setpoint_percent": round(float(np.mean(controlled_do)), 1),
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
        "lag_h": round(LAG_H * result.calibration["lag_factor"], 2),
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
        "rq_mean_growth": _rq_mean(rq, end_h=shift),
        "rq_mean_production": _rq_mean(rq, start_h=shift),
        "max_osmolality_mOsm_per_kg": round(max(r["Osmolality (mOsm/kg)"] for r in rows), 1),
        "peak_our_mmol_per_l_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 3),
        "min_do_percent": round(min(r["DO (%)"] for r in rows if r["Time (h)"] > 4.0), 2),
        "max_co2_offgas_percent": round(max(r["CO2 (%)"] for r in rows), 3),
        "max_ammonia_mM": round(max(r["Ammonia (mM)"] for r in rows), 3),
        "final_vcd": round(final["Viable Cell Density (10^6 cells/mL)"], 3),
        "glucose_min_after_feed_start": round(
            min(r["Glucose (g/L)"] for r in rows if r["Time (h)"] >= feed_start), 3
        ),
        "glucose_max_after_feed_start": round(
            max(r["Glucose (g/L)"] for r in rows if r["Time (h)"] >= feed_start), 3
        ),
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
        **biomass_yields(
            result.balance["species_ledger"], ("glucose",), unit=family.biomass_amount_unit
        ),
    }
    offline = [
        "Viable Cell Density (10^6 cells/mL)",
        "Viability (%)",
        "Product Concentration (g/L)",
    ]
    process = [
        "Glucose Delivered (kg)",
        "Amino Acids Delivered (kg)",
        "DO (%)",
        "Feed Delivered (kg)",
        "CER (mmol/L*hr)",
        "OUR (mmol/L*hr)",
        "O2 (%)",
        "CO2 (%)",
        "Vessel Weight (kg)",
        "pH",
        "Temperature (C)",
        "Agitation (RPM)",
        "Base Weight (kg)",
        "Vessel Volume (L)",
        "Sampled Volume (L)",
    ]
    assay = [
        "Amino Acids (g/L)",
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
    ]
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "mu_max_1_per_h": round(mu_max, 5),
            "qp_ref_pg_per_cell_day": round(qp_ref, 3),
            "death_sensitivity": round(death_factor, 4),
            "cell_dry_mass_g_per_1e6_cells_per_mL": CELL_DRY_MASS_G_PER_UNIT,
            "feed_start_h": round(feed_start, 3),
            "clone_modifiers": [clone_mu, clone_qp, clone_death],
            "medium_modifiers": [glc0, gln0_mm, aa0, medium_qp],
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={
            **result.balance,
            "clean_trajectory_carbon_audit": {k: round(v, 6) for k, v in audit.items()},
        },
        phases=default_phases(recipe, production_start_h=shift, feed_start_h=feed_start),
        events=default_events(
            recipe,
            feed_start_h=feed_start,
            production_start_h=shift,
            production_event_type="temperature_shift",
            production_description="Temperature shift to production setpoint",
        ),
        series_groups=standard_groups(offline, process, assay),
        sample_times_h=result.sample_times_h,
        planned_conditions={
            **planned,
            "feed_start_h": recipe.feed_start_h,
            "induction_h": recipe.induction_h,
            "temperature_shift_h": planned_shift_h,
        },
        recorded_conditions={
            **recorded,
            "feed_start_h": round(feed_start, 3),
            "production_start_h": round(shift, 3),
        },
        signatures=signatures,
        assay_plan={
            "Product Concentration (g/L)": {"from_h": 48.0},
            "Cell Specific Productivity (pg/cell/day)": {"from_h": 48.0},
            "Yield (%)": {"from_h": 48.0},
        },
    )
