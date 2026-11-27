"""Aerobic high-glucose *S. cerevisiae* ethanol fermentation on the mechanistic core.

The structure is the Sonnleitner & Kaeppeli (1986) bottleneck model. Glucose uptake follows
Monod kinetics up to ``qs_max``; the share that can be respired is capped by a fixed
respiratory capacity, and everything above that cap runs fermentatively to ethanol, glycerol
and CO2 (the Crabtree effect). Ethanol therefore appears from the first minute of growth on
100 g/L glucose, RQ jumps well above one, and the biomass yield collapses from the
respiratory 0.49 g/g to roughly 0.08 g/g. Growth is slowed by accumulating ethanol and
finally stopped by assimilable-nitrogen exhaustion while fermentation continues; viability
falls late with ethanol. Once glucose is gone the respiratory capacity is turned on ethanol
after a short derepression lag, giving the diauxic shift (RQ < 1, a slow second exponential)
in runs that outlive their sugar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.chemistry import AIR_O2_FRACTION
from scripts.synth_data.organisms.core import (
    Context,
    FeedSolution,
    Rates,
    State,
    biomass_yields,
    fit_exponential_phase,
    clean_trajectory_carbon_audit,
    label_modifier,
    microbial_reactor_config,
    monod,
    ratkowsky_factor,
    reporting_grid_rows,
    resolve_planned,
    rq_series,
    run_reactor,
    window_mean,
)
from scripts.synth_data.organisms.parametric import (
    CleanSimulation,
    default_events,
    default_phases,
    round_rows,
    standard_groups,
)

OFFLINE_METRICS = [
    "OD 600",
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "Viability (%)",
]
PROCESS_METRICS = [
    "DO (%)",
    "Glucose Delivered (kg)",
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
ASSAY_METRICS = [
    "Glucose (g/L)",
    "Ethanol (g/L)",
    "Glycerol (g/L)",
    "Total Nitrogen (g/L)",
    "Productivity (g/L/h)",
    "Yield (%)",
]

DEFAULTS: dict[str, Any] = {
    "temperature_c": 32.0,  # source: docs/synthetic-corpus-sources.md §4 (industrial 32-35 C)
    "feed_rate_g_l_h": 5.7,  # engineering judgement (sized for 150-180 g/L total sugar)
    "ph_setpoint": 5.0,  # source: docs/synthetic-corpus-sources.md §4 (VHG/lab runs at pH 5.0)
    "do_setpoint_percent": 20.0,  # engineering judgement
    "inoculum_density": 0.25,  # engineering judgement (pitch ~0.25 g DCW/L)
    "clone": "parent",
    "medium": "M1",
}

# Clone modifiers: (mu factor, glucose-uptake factor, glycerol-yield factor, ethanol
# tolerance factor, ethanol-yield factor). The panel is a designed spread for the
# clone-comparison study, not a measurement: A is the high-ethanol/low-glycerol winner,
# B a GPD1-knockdown-like low-glycerol strain whose ethanol gain is only the redox carbon it
# saves, C a near-parent, D a poor fermenter that leaves sugar behind, E a fast grower that
# spills redox into glycerol, F ethanol-sensitive and so stalls early. engineering judgement
CLONES: dict[str, tuple[float, float, float, float, float]] = {
    "parent": (1.00, 1.00, 1.00, 1.00, 1.000),
    "A": (1.00, 1.04, 0.62, 1.10, 1.055),
    "B": (0.98, 1.00, 0.38, 1.02, 1.015),
    "C": (1.00, 1.01, 0.97, 1.00, 1.000),
    "D": (0.90, 0.74, 1.20, 0.90, 0.960),
    "E": (1.15, 1.02, 1.55, 0.99, 0.975),
    "F": (0.98, 0.92, 1.06, 0.74, 0.990),
}
# Medium modifiers: (initial glucose g/L, initial assimilable nitrogen g/L). M1 is the
# current process. Batch glucose ~100 g/L is the lane specification; the nitrogen levels set
# where growth stops while fermentation continues. engineering judgement
MEDIA: dict[str, tuple[float, float]] = {
    "M1": (100.0, 0.65),
    "M2": (115.0, 0.55),
    "M3": (90.0, 0.82),
}

# --- kinetic constants -------------------------------------------------------------------
# mu_max at 30 C on excess glucose. This is the target the kinetics are built to hit
# (QS_MAX x YXS_FERMENTATIVE), not an input: the simulation reads it only to report the
# drawn mu_max in the truth parameters. source: docs/synthetic-corpus-sources.md §4
# (0.42 industrial DS28911, 0.38 CEN.PK113-7D, 0.35 on 2 % glucose)
MU_MAX_REF_1_PER_H = 0.40
# Ratkowsky band: growth optimum 30 C, industrial window 32-35 C, no growth above ~40 C.
# source: docs/synthetic-corpus-sources.md §4 (temperature row); the four parameters
# themselves are engineering judgement fitted to that window.
TEMP_MIN_C = 3.0
TEMP_MAX_C = 39.5
TEMP_RATKOWSKY_C = 0.28
TEMP_REF_C = 30.0
KS_GLUCOSE_G_PER_L = 0.15  # engineering judgement (Monod Ks for glucose transport)
KS_ETHANOL_G_PER_L = 0.6  # engineering judgement
# Respiratory bottleneck: critical specific glucose uptake 2.75 mmol/g DCW/h.
# source: docs/synthetic-corpus-sources.md §4 (Marc et al. 2013, 16.5 mC-mmol/g/h, D_crit 0.24)
QS_CRIT_MMOL_PER_G_H = 2.75
GLUCOSE_G_PER_MMOL = 0.180156
QS_OX_MAX_G_PER_G_H = QS_CRIT_MMOL_PER_G_H * GLUCOSE_G_PER_MMOL  # 0.495 g/g/h
# Oxygen demand of respiratory glucose catabolism at Yxs 0.49 g/g, from the electron balance
# (glucose 4.0 e/C-mol, biomass 4.2 e/C-mol): 12.4 mmol O2 per g glucose respired. The
# equivalent respiratory capacity is 6.2 mmol O2/g DCW/h. Postma et al. 1989 report 12
# mmol O2/g/h for CBS 8066, which would put D_crit near 0.47 1/h -- above every reported
# value -- so the Marc 2013 pair (uptake cap + D_crit) is used instead. engineering judgement
O2_PER_G_GLUCOSE_RESPIRED_MMOL = 12.4
# Total specific glucose uptake on excess glucose, 21 mmol/g DCW/h. Derived so that mu_max
# lands on 0.40 1/h while respiration is repressed by the glucose excess:
# 0.105 * 3.8 = 0.40 1/h. engineering judgement
QS_MAX_G_PER_G_H = 3.80
YXS_OXIDATIVE_G_PER_G = 0.49  # source: docs/synthetic-corpus-sources.md §4 (0.49 at D 0.10-0.25)
YXS_FERMENTATIVE_G_PER_G = 0.105  # source: §4 (0.20 g/g at D 0.40 and falling; 0.16 for CBS 8066)
MAINTENANCE_G_PER_G_H = 0.015  # engineering judgement
# Fermentative stoichiometry, per gram of the fermentative glucose share. The yield rises as
# growth stops because the anabolic carbon drain disappears: a growing culture puts 0.105 g/g
# into biomass and makes 0.38 g/g ethanol, a nitrogen-starved one makes 0.47 g/g, approaching
# the 0.511 g/g glycolytic maximum. source: docs/synthetic-corpus-sources.md §4
# (0.40 g/g aerobic batch on 40 g/L, 0.43 g/g VHG, theoretical 0.511; glycerol 7.4-10.5 g/L
# from 180-280 g/L sugar = 0.037-0.041 g/g); the growth-share ramp is engineering judgement.
Y_ETHANOL_GROWING_G_PER_G = 0.385
Y_ETHANOL_STARVED_G_PER_G = 0.470
Y_GLYCEROL_G_PER_G_FERMENTED = 0.030
# Every gram of glycerol the cell does not make frees carbon that leaves as ethanol and CO2
# in the glycolytic 2:1 split, so about 0.5 g of extra ethanol. engineering judgement
ETHANOL_PER_GLYCEROL_SPARED_G_PER_G = 0.50
# Share of the glucose electron input held back for respiration and maintenance, so the
# declared rates can never ask the core for negative oxygen uptake. engineering judgement
ELECTRON_BALANCE_MARGIN = 0.03
ETHANOL_THEORETICAL_YIELD_G_PER_G = 0.511  # source: §4 (Mutton et al. 2019)
# Electrons (mol e per gram) for the electron-balance guard, from the core's compound table:
# glucose 4.0, biomass 4.2, ethanol 6.0 and glycerol 4.667 electrons per C-mol.
ELECTRON_MOL_PER_G_GLUCOSE = (6.0 / 180.156) * 4.0
ELECTRON_MOL_PER_G_BIOMASS = (1.0 / 24.63) * 4.2
ELECTRON_MOL_PER_G_ETHANOL = (2.0 / 46.069) * 6.0
ELECTRON_MOL_PER_G_GLYCEROL = (3.0 / 92.094) * 4.667
# Ethanol oxidation after the diauxic shift. The specific rate is held well below what the
# glucose phase would allow, because oxidising ethanol costs about 42 mmol O2 per gram and an
# ethanol fermenter has little transfer capacity to spare; it is also what keeps the DO probe
# off its floor once glucose is gone. In this nitrogen-limited process the ethanol is burned
# for maintenance, so the literature 0.06-0.11 1/h second exponential does not appear (see
# Known limitations in the lane handoff).
# source: docs/synthetic-corpus-sources.md §4 (Ji et al. 2016); rate is engineering judgement
Q_ETHANOL_MAX_G_PER_G_H = 0.055
YXE_G_PER_G = 0.50  # engineering judgement; only matters when nitrogen is still available
DIAUXIC_DEREPRESSION_H = 1.6  # engineering judgement
# Ethanol inhibition: ~40 g/L halves growth, growth barely detectable at 63 g/L, mu ~0 at
# 87-95 g/L; fermentation tolerates more than growth.
# source: docs/synthetic-corpus-sources.md §4 (Ji 2025, Sheikhi 2025, Yang 2022)
ETHANOL_GROWTH_MAX_G_PER_L = 95.0
# Fermentation-rate inhibition, Levenspiel form (1 - E/E_max)^n: uptake stops at 105 g/L,
# which is inside the 87-120 g/L tolerance band, and the exponent is engineering judgement
# calibrated so a 48 h run finishes its sugar near harvest rather than in the first 15 h.
ETHANOL_UPTAKE_MAX_G_PER_L = 105.0
ETHANOL_UPTAKE_EXPONENT = 3.2
# Glucose repression of respiration. Above a few g/L glucose S. cerevisiae represses the
# respiratory chain, which is why RQ sits at 3-8 through the glucose phase and why the
# diauxic shift needs a derepression lag rather than starting instantly.
# source: docs/synthetic-corpus-sources.md §4 (trajectory signature: RQ jumps immediately and
# plateaus around 2-3.5; diauxic break needs a short lag); the half-repression constant is
# engineering judgement.
GLUCOSE_REPRESSION_G_PER_L = 0.8
# Repression is strong but not complete: a residual share of the respiratory chain keeps
# running, which is what holds RQ in the reported 3-8 band instead of sending it to 20.
# engineering judgement
RESPIRATION_FLOOR_FRACTION = 0.35
# Respiration has a high affinity for oxygen (Km around 1 uM, i.e. well under 1 % of air
# saturation), so ethanol oxidation is essentially DO-independent above a couple of percent.
# Giving it a steeper DO dependence turns the diauxic phase into a relaxation oscillator
# against the DO cascade and the probe trace becomes a square wave. engineering judgement
KS_DO_ETHANOL_PERCENT = 0.3
# Nitrogen: yeast biomass is ~7.5 % N (CH1.8O0.5N0.2). engineering judgement
NITROGEN_G_PER_G_BIOMASS = 0.075
KS_NITROGEN_G_PER_L = 0.012  # engineering judgement
# Death and viability
BASE_DEATH_1_PER_H = 0.0012  # engineering judgement
ETHANOL_DEATH_1_PER_H = 0.020  # engineering judgement
# Proton load: ammonium assimilation plus a small organic-acid spill. engineering judgement
PROTON_PER_G_BIOMASS_MMOL = 9.0
PROTON_PER_G_FERMENTED_MMOL = 0.30

# Run-to-run (biological replicate) spread of the drawn parameters, as relative standard
# deviations; the process_development profile doubles all of them. engineering judgement
SEED_SPREAD = {
    "mu": 0.030,
    "qs_max": 0.070,
    "glycerol_yield": 0.048,
    "ethanol_yield": 0.048,
    "nitrogen": 0.048,
    "tolerance": 0.120,
    "feed_start_h": 0.20,
}
GLUCOSE_FEED_G_PER_L = 600.0  # concentrated glucose syrup. engineering judgement
FEED_DENSITY_KG_PER_L = 1.28
FEED_WINDOW_FRACTION = 0.30  # feed runs for 30 % of the run after feed start. eng. judgement
# Ceiling on the fed sugar, so a long program does not push the total charge past the
# 150-180 g/L-equivalent this process is defined for. engineering judgement
FEED_TOTAL_MAX_G_PER_L = 82.0
BATCH_LAG_H = 1.5  # engineering judgement (pitched from a propagation culture)
OD_PER_G_DCW = 1.0 / 0.45  # engineering judgement (kept from the pre-port yeast model)
CRABTREE_ONSET_G_PER_L = 1.0
GLUCOSE_DEPLETION_G_PER_L = 0.5


@dataclass
class YeastFamily:
    """Specific-rate model for aerobic high-glucose *S. cerevisiae*."""

    planned: dict[str, Any]
    mu_factor: float
    qs_max: float
    y_glycerol: float
    y_ethanol_factor: float
    ethanol_tolerance: float
    feed_start_h: float
    feed_end_h: float
    feed_total_max_g: float
    nitrogen_initial_g: float
    initial_glucose_g: float
    initial_volume_l: float
    product_compound: str = "ethanol"
    biomass_g_per_unit: float = 1.0
    biomass_amount_unit: str = "g"
    dead_species: str = "dead_cells"
    hidden_species: frozenset[str] = frozenset({"dead_cells"})
    species_compounds: dict[str, str] = field(default_factory=lambda: {"dead_cells": "biomass"})

    def temperature_factor(self, temp_c: float) -> float:
        """Return mu_max(T)/mu_max(30 C) from the four-parameter Ratkowsky model."""
        return ratkowsky_factor(
            temp_c,
            t_min=TEMP_MIN_C,
            t_max=TEMP_MAX_C,
            c=TEMP_RATKOWSKY_C,
            t_ref=TEMP_REF_C,
        )

    def ph_factor(self, ph: float) -> float:
        """Return the growth factor for broth pH (optimum ~4.5, flat over 4.0-5.0).

        source: docs/synthetic-corpus-sources.md §4 (best biomass and mu at pH 4.00; VHG runs
        at pH 5.0); the width is engineering judgement.
        """
        return 1.0 / (1.0 + ((ph - 4.5) / 1.3) ** 4)

    def ethanol_ceiling(self, temp_c: float, ceiling_g_per_l: float) -> float:
        """Return the clone- and temperature-adjusted ethanol tolerance ceiling."""
        thermal = max(0.55, 1.0 - 0.030 * (temp_c - 30.0))
        return max(10.0, ceiling_g_per_l * self.ethanol_tolerance * thermal)

    def nitrogen_g_per_l(self, state: State) -> float:
        """Return residual assimilable nitrogen from the integrated consumption."""
        remaining = self.nitrogen_initial_g - state.custom.get("nitrogen_consumed_g", 0.0)
        return max(remaining, 0.0) / max(state.v, 1e-9)

    def ledger_pools(self, state: State) -> dict[str, float]:
        """Return the assimilable-nitrogen pool in g N/L."""
        return {"nitrogen": self.nitrogen_g_per_l(state)}

    def ledger_flows(self, state: State) -> dict[str, dict[str, float]]:
        """Return the nitrogen growth assimilated, in grams."""
        return {"nitrogen": {"consumed": state.custom.get("nitrogen_consumed_g", 0.0)}}

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates for the current state."""
        glucose = max(state.species.get("glucose", 0.0), 0.0)
        ethanol = max(state.species.get("ethanol", 0.0), 0.0)
        nitrogen = self.nitrogen_g_per_l(state)
        temp_f = self.temperature_factor(state.temp_c)
        ph_f = self.ph_factor(state.ph)
        growth_ceiling = self.ethanol_ceiling(state.temp_c, ETHANOL_GROWTH_MAX_G_PER_L)
        uptake_ceiling = self.ethanol_ceiling(state.temp_c, ETHANOL_UPTAKE_MAX_G_PER_L)
        f_growth_ethanol = max(0.0, 1.0 - ethanol / growth_ceiling)
        f_uptake_ethanol = max(0.0, 1.0 - ethanol / uptake_ceiling) ** ETHANOL_UPTAKE_EXPONENT
        # --- glucose uptake and the respiratory bottleneck ---------------------------------
        qs = monod(glucose, self.qs_max, KS_GLUCOSE_G_PER_L)
        qs *= temp_f * ctx.lag_factor * f_uptake_ethanol
        # The respiratory branch needs oxygen, so its capacity closes down as DO falls; the
        # flux it gives up stays fermentative instead of disappearing (Pasteur in reverse).
        base_capacity = QS_OX_MAX_G_PER_G_H * temp_f * ctx.lag_factor
        base_capacity *= state.do_percent / (1.0 + state.do_percent)
        # Glucose represses the respiratory chain, and ethanol slows the whole central
        # metabolism, so the respiratory capacity carries the same ethanol factor as uptake.
        # Without that the oxidative share would grow as ethanol slows glycolysis and the
        # culture would end up respiring its sugar instead of fermenting it.
        repression = RESPIRATION_FLOOR_FRACTION + (1.0 - RESPIRATION_FLOOR_FRACTION) / (
            1.0 + glucose / GLUCOSE_REPRESSION_G_PER_L
        )
        respiratory_capacity = base_capacity * repression * f_uptake_ethanol
        qs_ox = min(qs, respiratory_capacity)
        qs_ferm = max(qs - qs_ox, 0.0)
        # --- diauxic ethanol oxidation on the same respiratory capacity --------------------
        # Oxidising ethanol does not run through the inhibited glycolytic steps, so it keeps
        # the milder linear ethanol factor rather than the fermentation one.
        derepressed = min(1.0, state.custom.get("diauxic_clock_h", 0.0) / DIAUXIC_DEREPRESSION_H)
        ethanol_capacity = QS_OX_MAX_G_PER_G_H * temp_f * ctx.lag_factor
        ethanol_capacity *= repression * f_growth_ethanol
        ethanol_capacity *= state.do_percent / (KS_DO_ETHANOL_PERCENT + state.do_percent)
        spare_capacity = max(ethanol_capacity - qs_ox, 0.0) / max(QS_OX_MAX_G_PER_G_H, 1e-9)
        q_ethanol = (
            monod(ethanol, Q_ETHANOL_MAX_G_PER_G_H, KS_ETHANOL_G_PER_L)
            * derepressed
            * spare_capacity
            * temp_f
            / (1.0 + glucose / 0.10)
        )
        # --- growth ------------------------------------------------------------------------
        mu_glucose = YXS_OXIDATIVE_G_PER_G * max(qs_ox - MAINTENANCE_G_PER_G_H, 0.0)
        mu_glucose += YXS_FERMENTATIVE_G_PER_G * qs_ferm
        mu = (mu_glucose + YXE_G_PER_G * q_ethanol) * self.mu_factor
        mu *= ph_f * f_growth_ethanol * monod(nitrogen, 1.0, KS_NITROGEN_G_PER_L)
        # --- products ----------------------------------------------------------------------
        mu_potential = YXS_OXIDATIVE_G_PER_G * max(qs_ox - MAINTENANCE_G_PER_G_H, 0.0)
        mu_potential += YXS_FERMENTATIVE_G_PER_G * qs_ferm
        growth_share = min(max(mu / max(mu_potential, 1e-9), 0.0), 1.0)
        y_ethanol = Y_ETHANOL_STARVED_G_PER_G - growth_share * (
            Y_ETHANOL_STARVED_G_PER_G - Y_ETHANOL_GROWING_G_PER_G
        )
        y_ethanol *= self.y_ethanol_factor
        y_ethanol += ETHANOL_PER_GLYCEROL_SPARED_G_PER_G * (
            Y_GLYCEROL_G_PER_G_FERMENTED - self.y_glycerol
        )
        y_ethanol = min(y_ethanol, self.max_ethanol_yield(qs, qs_ferm, mu))
        q_ethanol_formed = y_ethanol * qs_ferm
        q_glycerol = self.y_glycerol * qs_ferm
        death = BASE_DEATH_1_PER_H + ETHANOL_DEATH_1_PER_H * (ethanol / growth_ceiling) ** 4
        consumption = {"glucose": qs * state.x}
        if q_ethanol > 0.0:
            consumption["ethanol"] = q_ethanol * state.x
        production = {
            "ethanol": q_ethanol_formed * state.x,
            "glycerol": q_glycerol * state.x,
        }
        proton = PROTON_PER_G_BIOMASS_MMOL * mu * state.x
        proton += PROTON_PER_G_FERMENTED_MMOL * qs_ferm * state.x
        diauxic_rate = 1.0 if glucose < GLUCOSE_DEPLETION_G_PER_L and ethanol > 1.0 else 0.0
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            proton_mmol_per_l_h=proton,
            custom={
                "nitrogen_consumed_g": NITROGEN_G_PER_G_BIOMASS * mu * state.x * state.v,
                "diauxic_clock_h": diauxic_rate,
                "glucose_oxidative_g": qs_ox * state.x * state.v,
                "glucose_fermentative_g": qs_ferm * state.x * state.v,
                "ethanol_formed_g": q_ethanol_formed * state.x * state.v,
            },
        )

    def max_ethanol_yield(self, qs: float, qs_ferm: float, mu: float) -> float:
        """Return the highest ethanol yield the electron balance leaves room for.

        Ethanol (6 e per C-mol) is more reduced than glucose (4 e per C-mol), so biomass,
        glycerol and ethanol together can never carry more electrons than the glucose taken
        up. Without this guard a strongly inhibited, glycerol-heavy clone could ask the core
        for negative oxygen uptake, which is not a physical state.
        """
        if qs_ferm <= 1e-9:
            return Y_ETHANOL_STARVED_G_PER_G
        available = ELECTRON_MOL_PER_G_GLUCOSE * qs * (1.0 - ELECTRON_BALANCE_MARGIN)
        available -= ELECTRON_MOL_PER_G_BIOMASS * mu
        available -= ELECTRON_MOL_PER_G_GLYCEROL * self.y_glycerol * qs_ferm
        return max(available / (ELECTRON_MOL_PER_G_ETHANOL * qs_ferm), 0.0)

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """Constant concentrated-glucose feed at the planned g/L/h over the feed window."""
        if state.time_h < self.feed_start_h or state.time_h >= self.feed_end_h:
            return {}
        if state.delivered_kg.get("glucose", 0.0) * 1000.0 >= self.feed_total_max_g:
            return {}
        grams_per_h = ctx.planned["feed_rate_g_l_h"] * state.v
        return {"glucose_feed": grams_per_h / GLUCOSE_FEED_G_PER_L}

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """No bolus additions."""
        return {}

    def temperature_setpoint(self, time_h: float, ctx: Context) -> float:
        """One fermentation temperature throughout; there is no production shift."""
        return ctx.planned["temperature_c"]

    def columns(self, state: State, rates: Rates, ctx: Context) -> dict[str, float]:
        """Return the yeast specific columns."""
        ethanol = state.species.get("ethanol", 0.0)
        dead = state.species.get("dead_cells", 0.0)
        glucose_consumed_g = (
            self.initial_glucose_g
            + state.delivered_kg.get("glucose", 0.0) * 1000.0
            - state.species.get("glucose", 0.0) * state.v
        )
        ethanol_g = ethanol * state.v
        yield_percent = 0.0
        if glucose_consumed_g > 1e-6:
            yield_percent = (
                100.0 * ethanol_g / glucose_consumed_g / ETHANOL_THEORETICAL_YIELD_G_PER_G
            )
        return {
            "OD 600": state.x * OD_PER_G_DCW,
            "Dry Cell Weight (g/L)": state.x,
            "Product Concentration (g/L)": ethanol,
            "Ethanol (g/L)": ethanol,
            "Glucose (g/L)": state.species.get("glucose", 0.0),
            "Glycerol (g/L)": state.species.get("glycerol", 0.0),
            "Total Nitrogen (g/L)": self.nitrogen_g_per_l(state),
            "Viability (%)": 100.0 * state.x / max(state.x + dead, 1e-9),
            "Glucose Delivered (kg)": state.delivered_kg.get("glucose", 0.0),
            "Productivity (g/L/h)": ethanol / state.time_h if state.time_h > 0 else 0.0,
            "Yield (%)": min(yield_percent, 100.0),
        }


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate an aerobic high-glucose yeast ethanol fermentation."""
    rng = np.random.default_rng(recipe.seed)
    planned = resolve_planned(recipe, DEFAULTS)
    spread = 2.0 if recipe.anomaly_profile == "process_development" else 1.0
    clone_mu, clone_qs, clone_glycerol, clone_tolerance, clone_ethanol = CLONES.get(
        planned["clone"],
        (
            label_modifier(planned["clone"], "yeast-mu", 0.08),
            label_modifier(planned["clone"], "yeast-qs", 0.10),
            label_modifier(planned["clone"], "yeast-glycerol", 0.30),
            label_modifier(planned["clone"], "yeast-tolerance", 0.10),
            label_modifier(planned["clone"], "yeast-ethanol", 0.04),
        ),
    )
    medium_glucose, medium_nitrogen = MEDIA.get(
        planned["medium"],
        (
            100.0 * label_modifier(planned["medium"], "yeast-glucose", 0.12),
            0.65 * label_modifier(planned["medium"], "yeast-nitrogen", 0.18),
        ),
    )
    mu_factor = clone_mu * float(rng.normal(1.0, SEED_SPREAD["mu"] * spread))
    qs_max = QS_MAX_G_PER_G_H * clone_qs * float(rng.normal(1.0, SEED_SPREAD["qs_max"] * spread))
    y_glycerol = Y_GLYCEROL_G_PER_G_FERMENTED * clone_glycerol
    y_glycerol *= float(rng.normal(1.0, SEED_SPREAD["glycerol_yield"] * spread))
    # Pitch-to-pitch variation: how completely the culture converts its sugar and how much
    # assimilable nitrogen the medium lot carries are the two biggest replicate levers.
    y_ethanol_factor = clone_ethanol * float(rng.normal(1.0, SEED_SPREAD["ethanol_yield"] * spread))
    medium_nitrogen *= float(rng.normal(1.0, SEED_SPREAD["nitrogen"] * spread))
    tolerance = clone_tolerance * float(rng.normal(1.0, SEED_SPREAD["tolerance"] * spread))
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, SEED_SPREAD["feed_start_h"] * spread))
    if recipe.anomaly_profile == "process_development":
        # Deliberate small deviation: the feed is started late on development runs.
        feed_start += 2.5
    if recipe.anomaly_profile == "underperforming":
        # Physical cause: a sluggish, ethanol-sensitive pitch leaves residual sugar at harvest.
        qs_max *= 0.56
        tolerance *= 0.70
    feed_end = min(recipe.duration_h, feed_start + FEED_WINDOW_FRACTION * recipe.duration_h)
    config = microbial_reactor_config(
        recipe.scale_l,
        planned,
        buffer_capacity_mmol_per_l_ph=12.0,
        base_molarity=4.0,  # 4 M sodium hydroxide
        base_density_kg_per_l=1.15,
        # An ethanol fermenter is swept harder than an aerobic vessel (the broth has to lose
        # its CO2) and has no oxygen skid to enrich with, so the DO cascade tops out on air.
        # engineering judgement
        airflow_min_vvm=1.2,
        airflow_max_vvm=3.0,
        o2_enrichment_max_fraction=AIR_O2_FRACTION,
    )
    family = YeastFamily(
        planned=planned,
        mu_factor=mu_factor,
        qs_max=qs_max,
        y_glycerol=y_glycerol,
        y_ethanol_factor=y_ethanol_factor,
        ethanol_tolerance=tolerance,
        feed_start_h=feed_start,
        feed_end_h=feed_end,
        feed_total_max_g=FEED_TOTAL_MAX_G_PER_L * config.initial_volume_l,
        nitrogen_initial_g=medium_nitrogen * config.initial_volume_l,
        initial_glucose_g=medium_glucose * config.initial_volume_l,
        initial_volume_l=config.initial_volume_l,
    )
    result = run_reactor(
        recipe,
        family,
        config,
        {
            "glucose_feed": FeedSolution(
                "glucose_feed", {"glucose": GLUCOSE_FEED_G_PER_L}, FEED_DENSITY_KG_PER_L
            )
        },
        planned=planned,
        rng=rng,
        initial_species={
            "glucose": medium_glucose,
            "ethanol": 0.0,
            "glycerol": 0.0,
            "dead_cells": 0.0,
        },
        initial_biomass=planned["inoculum_density"],
        initial_custom={
            "nitrogen_consumed_g": 0.0,
            "diauxic_clock_h": 0.0,
            "glucose_oxidative_g": 0.0,
            "glucose_fermentative_g": 0.0,
            "ethanol_formed_g": 0.0,
        },
        lag_h=BATCH_LAG_H,
        sampling_profile="microbial",
        batch_end_h=feed_start,
        event_times_h=(feed_start, feed_end),
    )
    rows = result.rows
    final = rows[-1]
    audit = clean_trajectory_carbon_audit(
        rows,
        substrate_columns={"Glucose (g/L)": "glucose", "Glycerol (g/L)": "glycerol"},
        delivered_columns={"Glucose Delivered (kg)": "glucose"},
        biomass_column="Dry Cell Weight (g/L)",
        biomass_g_per_unit=1.0,
        product_column="Ethanol (g/L)",
        product_compound="ethanol",
    )
    signatures, derived = _signatures(rows, result, family, recipe, feed_start)
    # Mean over the interval the pump actually ran: the feed stops early once the sugar
    # ceiling is reached, and averaging over the idle tail would understate the set rate.
    delivered_total = rows[-1]["Glucose Delivered (kg)"]
    feed_stop = next(
        (r["Time (h)"] for r in rows if r["Glucose Delivered (kg)"] >= delivered_total - 1e-9),
        feed_end,
    )
    feed_rows = [r for r in rows if feed_start <= r["Time (h)"] <= feed_stop]
    mean_feed_g_l_h = 0.0
    if len(feed_rows) > 1:
        delivered = feed_rows[-1]["Glucose Delivered (kg)"] - feed_rows[0]["Glucose Delivered (kg)"]
        span_h = feed_rows[-1]["Time (h)"] - feed_rows[0]["Time (h)"]
        mean_feed_g_l_h = (
            delivered
            * 1000.0
            / span_h
            / window_mean(feed_rows, "Vessel Volume (L)", feed_start, feed_stop)
        )
    recorded = {
        **result.recorded,
        "feed_rate_g_l_h": round(mean_feed_g_l_h, 3),
        "inoculum_density": round(rows[0]["Dry Cell Weight (g/L)"], 4),
        "clone": planned["clone"],
        "medium": planned["medium"],
    }
    truth_metrics = {
        "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
        "final_ethanol_g_per_L": round(final["Ethanol (g/L)"], 3),
        "final_glycerol_g_per_L": round(final["Glycerol (g/L)"], 3),
        "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
        "peak_ethanol_g_per_L": signatures["peak_ethanol_g_per_L"],
        "residual_glucose_g_per_L": round(final["Glucose (g/L)"], 3),
        "glucose_consumed_g_per_L": round(derived["glucose_consumed_g_per_l"], 3),
        "ethanol_yield_g_per_g": signatures["ethanol_yield_g_per_g"],
        "final_viability_percent": signatures["final_viability_percent"],
        "peak_OUR_mmol_per_L_per_h": signatures["peak_our_mmol_per_l_h"],
        "productivity_g_per_L_per_h": round(final["Productivity (g/L/h)"], 4),
        **biomass_yields(result.balance["species_ledger"], ("glucose",)),
    }
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "mu_max_1_per_h": round(MU_MAX_REF_1_PER_H * mu_factor, 4),
            "qs_max_g_per_g_per_h": round(qs_max, 4),
            "qs_respiratory_cap_g_per_g_per_h": round(QS_OX_MAX_G_PER_G_H, 4),
            "qo2_respiratory_cap_mmol_per_g_per_h": round(
                QS_OX_MAX_G_PER_G_H * O2_PER_G_GLUCOSE_RESPIRED_MMOL, 3
            ),
            "Yxs_oxidative_g_per_g": YXS_OXIDATIVE_G_PER_G,
            "Yxs_fermentative_g_per_g": YXS_FERMENTATIVE_G_PER_G,
            "Y_ethanol_growing_g_per_g_fermented": Y_ETHANOL_GROWING_G_PER_G,
            "Y_ethanol_starved_g_per_g_fermented": Y_ETHANOL_STARVED_G_PER_G,
            "Y_glycerol_g_per_g_fermented": round(y_glycerol, 5),
            "ethanol_tolerance_factor": round(tolerance, 4),
            "ethanol_growth_ceiling_g_per_L": round(
                family.ethanol_ceiling(planned["temperature_c"], ETHANOL_GROWTH_MAX_G_PER_L), 2
            ),
            "nitrogen_initial_g_per_L": round(medium_nitrogen, 4),
            "feed_start_h": round(feed_start, 3),
            "feed_end_h": round(feed_end, 3),
            "clone_modifiers": [
                clone_mu,
                clone_qs,
                clone_glycerol,
                clone_tolerance,
                clone_ethanol,
            ],
            "ethanol_yield_factor": round(y_ethanol_factor, 4),
            "medium_modifiers": [medium_glucose, medium_nitrogen],
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={
            **result.balance,
            "clean_trajectory_carbon_audit": {k: round(v, 6) for k, v in audit.items()},
        },
        phases=default_phases(recipe, production_start_h=feed_start, feed_start_h=feed_start),
        events=default_events(recipe, feed_start_h=feed_start, production_start_h=None),
        series_groups=standard_groups(OFFLINE_METRICS, PROCESS_METRICS, ASSAY_METRICS),
        sample_times_h=result.sample_times_h,
        planned_conditions={
            **planned,
            "feed_start_h": recipe.feed_start_h,
            "induction_h": recipe.induction_h,
        },
        recorded_conditions={
            **recorded,
            "feed_start_h": round(feed_start, 3),
            "production_start_h": round(feed_start, 3),
        },
        signatures=signatures,
        assay_plan={
            "Productivity (g/L/h)": {"from_h": 2.0},
            "Yield (%)": {"from_h": 2.0},
        },
    )


def _signatures(
    rows: list[dict[str, float]],
    result: Any,
    family: YeastFamily,
    recipe: RunRecipe,
    feed_start: float,
) -> tuple[dict[str, Any], dict[str, float]]:
    """Return the checkable facts for one run plus the derived quantities truth reuses."""
    final = rows[-1]
    crabtree_onset = _first_time(rows, "Ethanol (g/L)", CRABTREE_ONSET_G_PER_L)
    depletion = next(
        (
            r["Time (h)"]
            for r in rows
            if r["Time (h)"] > family.feed_start_h
            and r["Glucose (g/L)"] < GLUCOSE_DEPLETION_G_PER_L
        ),
        None,
    )
    ethanol = [r["Ethanol (g/L)"] for r in rows]
    peak_idx = int(np.argmax(ethanol))
    peak_ethanol_h = rows[peak_idx]["Time (h)"]
    diauxic_shift_h = None
    if depletion is not None and ethanol[-1] < 0.985 * ethanol[peak_idx]:
        diauxic_shift_h = round(depletion + DIAUXIC_DEREPRESSION_H, 2)
    fit = _fit_growth(reporting_grid_rows(rows, recipe.dt_h), depletion)
    rq = rq_series(rows)
    fermentative_end = depletion if depletion is not None else recipe.duration_h
    batch_rq = [v for t, v in rq if 2.0 <= t < min(feed_start, fermentative_end)]
    feed_rq = [v for t, v in rq if feed_start <= t < fermentative_end]
    fermentative_rq = [v for t, v in rq if 2.0 <= t < fermentative_end]
    production_start = feed_start
    production_rq = [v for t, v in rq if t >= production_start]
    diauxic_rq = (
        [v for t, v in rq if diauxic_shift_h is not None and t >= diauxic_shift_h]
        if diauxic_shift_h is not None
        else []
    )
    glucose_consumed_g = (
        family.initial_glucose_g
        + final["Glucose Delivered (kg)"] * 1000.0
        - final["Glucose (g/L)"] * final["Vessel Volume (L)"]
    )
    # Yield on the cumulative model bookkeeping, so withdrawing samples (which removes both
    # ethanol and broth) does not bias it the way a final-concentration ratio would.
    metabolised_g = result.state.custom.get("glucose_fermentative_g", 0.0)
    metabolised_g += result.state.custom.get("glucose_oxidative_g", 0.0)
    ethanol_formed_g = result.state.custom.get("ethanol_formed_g", 0.0)
    ethanol_yield = ethanol_formed_g / max(metabolised_g, 1e-9)
    signatures: dict[str, Any] = {
        "mu_max_fit_1_per_h": round(fit["mu_1_per_h"], 4),
        "doubling_time_h": round(fit["doubling_time_h"], 3),
        "exponential_phase_r2": round(fit["r2"], 5),
        "exponential_window_h": [round(fit["start_h"], 2), round(fit["end_h"], 2)],
        "lag_h": round(BATCH_LAG_H * result.calibration["lag_factor"], 3),
        "crabtree_onset_h": round(crabtree_onset, 2) if crabtree_onset is not None else None,
        "glucose_depletion_h": round(depletion, 2) if depletion is not None else None,
        "peak_ethanol_g_per_L": round(ethanol[peak_idx], 3),
        "peak_ethanol_h": round(peak_ethanol_h, 2),
        "final_ethanol_g_per_L": round(ethanol[-1], 3),
        "ethanol_yield_g_per_g": round(ethanol_yield, 4),
        "ethanol_yield_percent_of_theoretical": round(
            100.0 * ethanol_yield / ETHANOL_THEORETICAL_YIELD_G_PER_G, 2
        ),
        "glycerol_final_g_per_L": round(final["Glycerol (g/L)"], 3),
        "residual_glucose_g_per_L": round(final["Glucose (g/L)"], 3),
        "final_nitrogen_g_per_L": round(final["Total Nitrogen (g/L)"], 4),
        "fermentative_glucose_fraction": round(
            result.state.custom.get("glucose_fermentative_g", 0.0)
            / max(
                result.state.custom.get("glucose_fermentative_g", 0.0)
                + result.state.custom.get("glucose_oxidative_g", 0.0),
                1e-9,
            ),
            4,
        ),
        "rq_max": round(max(v for _, v in rq), 3) if rq else None,
        "rq_mean_batch": round(float(np.mean(batch_rq)), 3) if batch_rq else None,
        "rq_mean_feed_phase": round(float(np.mean(feed_rq)), 3) if feed_rq else None,
        "rq_mean_fermentative": round(float(np.mean(fermentative_rq)), 3)
        if fermentative_rq
        else None,
        "rq_mean_production": round(float(np.mean(production_rq)), 3) if production_rq else None,
        "rq_mean_diauxic": round(float(np.mean(diauxic_rq)), 3) if diauxic_rq else None,
        "diauxic_shift_h": diauxic_shift_h,
        "final_viability_percent": round(final["Viability (%)"], 2),
        "peak_our_mmol_per_l_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 2),
        "min_do_percent": round(min(r["DO (%)"] for r in rows if r["Time (h)"] > 2.0), 2),
        "max_co2_offgas_percent": round(max(r["CO2 (%)"] for r in rows), 3),
        "sample_count": len(result.sample_times_h),
    }
    derived = {"glucose_consumed_g_per_l": glucose_consumed_g / family.initial_volume_l}
    return signatures, derived


def _first_time(rows: list[dict[str, float]], column: str, threshold: float) -> float | None:
    """Return the first time a column crosses a threshold, or None."""
    return next((r["Time (h)"] for r in rows if r[column] >= threshold), None)


def _fit_growth(rows: list[dict[str, float]], depletion: float | None) -> dict[str, float]:
    """Fit the exponential phase on a sub-sampled window before ethanol arrests growth.

    The window opens after the lag and closes when the specific growth rate has fallen to
    80 % of its peak (nitrogen exhaustion or ethanol inhibition, both visible in the data).
    Rows are thinned to 0.25 h so the window search stays inside the runtime budget.
    """
    mu_series = [
        (r["Time (h)"], r["Specific Growth Rate (1/h)"]) for r in rows if r["Time (h)"] > 1.0
    ]
    peak_mu = max((mu for _, mu in mu_series), default=0.0)
    end_h = next(
        (t for t, mu in mu_series if mu < 0.80 * peak_mu and t > 3.0),
        depletion if depletion is not None else rows[-1]["Time (h)"],
    )
    interval_h = max(rows[1]["Time (h)"] - rows[0]["Time (h)"], 1e-6)
    fit_rows = reporting_grid_rows(rows, interval_h * max(1, round(0.25 / interval_h)))
    window = [r for r in fit_rows if 1.5 <= r["Time (h)"] <= end_h]
    if len(window) < 5:
        window = [r for r in fit_rows if 1.5 <= r["Time (h)"] <= max(end_h, 6.0)]
    return fit_exponential_phase(
        [r["Time (h)"] for r in window],
        [r["Dry Cell Weight (g/L)"] for r in window],
        min_points=5,
    )
