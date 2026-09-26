"""E. coli glucose fed-batch with induced recombinant protein on the mechanistic core.

Growth follows Monod kinetics with a Ratkowsky temperature band, acetate overflow above the
maximum respiratory glucose uptake rate, acetate reassimilation under glucose limitation once
overflow stops, an induction burden that scales with inducer concentration and temperature,
and Luedeking-Piret product formation whose soluble fraction falls sigmoidally with
temperature (inclusion bodies). Induction also knocks respiratory capacity down transiently,
so a strong induction at 37 C pushes the (fixed) feed past what the cells can oxidise and
acetate overshoots - the deliberate temperature x inducer interaction of the induction DoE.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.core import (
    COMPOUNDS,
    Context,
    FeedSolution,
    Rates,
    State,
    fit_exponential_phase,
    clean_trajectory_carbon_audit,
    label_modifier,
    microbial_reactor_config,
    monod,
    q10_factor,
    ratkowsky_factor,
    reporting_grid_rows,
    resolve_planned,
    rq_series,
    scale_tier,
    run_reactor,
)
from scripts.synth_data.organisms.parametric import (
    CleanSimulation,
    default_events,
    default_phases,
    round_rows,
    standard_groups,
)

# Re-exported for callers that audited the earlier single-family implementation.
BIOMASS_CARBON_FRACTION_G_PER_G = COMPOUNDS["biomass"].carbon_mol_per_g * 12.011
PRODUCT_CARBON_FRACTION_G_PER_G = COMPOUNDS["protein"].carbon_mol_per_g * 12.011

OFFLINE_METRICS = ["OD 600", "Product (kg)"]
PROCESS_METRICS = [
    "DO (%)",
    "Glucose Delivered (kg)",
    "Feed Delivered (kg)",
    "CER (mmol/L*hr)",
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
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "Productivity (g/L/h)",
    "Yield (%)",
]

DEFAULTS: dict[str, Any] = {
    "temperature_c": 37.0,
    "production_temperature_c": 30.0,
    "temperature_shift_h": None,  # resolved to induction_h
    "inducer_mm": 0.5,
    "feed_rate_g_l_h": 4.5,
    "ph_setpoint": 7.0,
    "do_setpoint_percent": 30.0,
    "inoculum_density": 0.15,
    "clone": "parent",
    "medium": "M1",
}
# Clone modifiers: (mu_max, qP, burden sensitivity); parent is the baseline strain.
# engineering judgement
CLONES: dict[str, tuple[float, float, float]] = {
    "parent": (1.0, 1.0, 1.0),
    "A": (1.02, 1.3, 0.9),
    "B": (0.97, 1.2, 0.85),
    "C": (1.0, 1.05, 1.0),
    "D": (0.94, 0.8, 1.15),
    "E": (1.05, 0.95, 1.0),
    "F": (0.9, 0.7, 1.2),
}
# Medium modifiers: (batch glucose charge factor, yield factor, mu factor); M1 is the current
# process. `M1-L2` is a second lot of the current medium: the block-2 nuisance factor for the
# induction DoE (see handoff f1-ecoli-cho.md, BLOCK_TWO_OVERRIDES). engineering judgement.
MEDIA: dict[str, tuple[float, float, float]] = {
    "M1": (1.0, 1.0, 1.0),
    "M1-L2": (1.0, 0.955, 0.96),
    "M2": (1.05, 1.05, 1.06),
    "M3": (1.1, 1.1, 1.12),
}
# The batch glucose charge is not a free parameter: it is designed so the batch exhausts a
# little before the programmed feed start, because the DO spike at exhaustion is the cue
# operators feed on. It is sized from the nominal strain, medium and growth temperature, so
# run-to-run variation in mu still moves the exhaustion time (and a different inoculum still
# lengthens or shortens the batch), but the vessel is never charged for a strain it does not
# have. source: docs/synthetic-corpus-sources.md §1 (trajectory signature: "That spike is the
# cue to start the feed"); the numbers below are engineering judgement.
BATCH_DESIGN_MARGIN_H = 0.35
BATCH_DESIGN_YIELD_G_PER_G = 0.45
BATCH_DESIGN_GROWTH_DERATE = 0.87
BATCH_CHARGE_LIMITS_G_PER_L = (3.0, 40.0)


def batch_glucose_charge_g_per_l(
    recipe: RunRecipe,
    planned: dict[str, Any],
    *,
    clone_mu: float,
    medium_mu: float,
    medium_charge: float,
) -> float:
    """Return the batch glucose charge that exhausts just before the feed starts."""
    mu_design = (
        recipe.mu_max_1_per_h
        * clone_mu
        * medium_mu
        * ratkowsky_factor(planned["temperature_c"], t_min=5.6, t_max=47.0, c=0.22, t_ref=37.0)
        * BATCH_DESIGN_GROWTH_DERATE
    )
    grow_h = max(1.0, recipe.feed_start_h - BATCH_LAG_H - BATCH_DESIGN_MARGIN_H)
    x0 = DEFAULTS["inoculum_density"]
    charge = medium_charge * x0 * (math.exp(mu_design * grow_h) - 1.0)
    charge /= BATCH_DESIGN_YIELD_G_PER_G
    low, high = BATCH_CHARGE_LIMITS_G_PER_L
    return min(max(charge, low), high)


# 0.4 g DCW per OD600 unit. engineering judgement (no opened source in §1 tabulates the
# OD-to-DCW factor; 0.3-0.5 is the range quoted informally for E. coli).
OD_PER_G_DCW = 1.0 / 0.4
GLUCOSE_FEED_G_PER_L = 500.0
BATCH_LAG_H = 1.0
# Exponential feed setpoint, non-induced fed-batch.
# source: docs/synthetic-corpus-sources.md §1 (Gupta & Edula 2021: mu_set 0.12-0.22 1/h)
MU_SET_FEED_1_PER_H = 0.20
# The pump is cut back at induction: the culture is asked to make protein, not biomass, and
# the reduced feed is what keeps the oxygen demand inside the vessel's transfer ceiling.
# source: docs/synthetic-corpus-sources.md §1 (Gupta & Edula 2021: mu_set falls to ~0.1 1/h
# after induction); the exact fraction is engineering judgement.
POST_INDUCTION_FEED_FRACTION = 0.55
# The pump ramps in over a few minutes rather than stepping from nothing to full rate, which
# is both how a pump is started and what keeps the DO cascade from being caught flat-footed
# by a starved culture suddenly respiring again. engineering judgement.
FEED_SOFT_START_TAU_H = 0.3
# Acetate inhibition constant on growth and uptake (g/L).
# source: docs/synthetic-corpus-sources.md §1 (Millard et al. 2021: mu falls monotonically
# over 10-100 mM, i.e. 0.6-6 g/L acetate)
ACETATE_KI_G_PER_L = 5.0
# Acetate toxicity is carried by the undissociated acid, so the same acetate concentration
# bites harder at low pH; the growth optimum itself is a narrow bell around pH 7.0.
# engineering judgement (the acetate pKa is textbook; §1 has no pH row for E. coli).
ACETIC_ACID_PKA = 4.76
PH_OPTIMUM = 7.0
PH_WIDTH_LOW = 0.85
PH_WIDTH_HIGH = 1.10
# Fraction of overflow carbon leaving as acetate, and the acetate co-consumption rate.
# engineering judgement; the switch to co-consumption near 0.6 g/L is Millard et al. 2021.
ACETATE_OVERFLOW_YIELD_G_PER_G = 0.62
ACETATE_UPTAKE_G_PER_G_H = 0.07
# Below this the acetate pool is numerically empty (0.1 mg/L is far under any assay LOQ);
# emitting a rate against it makes the shared implicit substrate step cancel to zero and
# stalls the whole step. engineering judgement.
ACETATE_UPTAKE_FLOOR_G_PER_L = 1e-4
# Acetate excreted from oxidised glucose when the TCA/respiratory node is impaired after
# induction, cubic in the severity of the impairment so only a hard induction spills much.
# engineering judgement; the mechanism (uptake outrunning respiratory capacity) is
# docs/synthetic-corpus-sources.md §1 (Xu, Jahic & Enfors 1999).
ACETATE_STRESS_YIELD_G_PER_G = 0.78
# Product: Q10 of the synthesis rate and the induction-stress penalty on qP.
# engineering judgement calibrated to §1 (Cardoso et al. 2020 measured 3.1/3.8/3.4 g/L soluble
# at 27/32/37 C, i.e. an optimum between the extremes, and Larentis et al. 2014 measured
# -23 % titer going from 0.1 to 1.0 mM IPTG in flasks).
QP_SYNTHESIS_Q10 = 2.9
QP_STRESS_GAIN = 0.9
# Half-saturation of the IPTG dose-response. engineering judgement: Muhlmann et al. 2017
# report the best concentration at 0.05-0.1 mM, which is an optimum rather than a
# half-saturation; 0.15 mM keeps 0.1 mM clearly sub-saturating as the DoE needs.
INDUCER_HALF_SATURATION_MM = 0.15
QP_STRESS_KI_MM = 0.30
# The recipe's Luedeking-Piret coefficients are calibrated at this reference induction
# condition; the temperature and stress factors are normalised to it so a recipe change means
# the same thing at every level of the DoE. QP_GAIN then places the reference titer inside
# the §1 soluble-titer band (Cardoso et al. 2020 measured 3.1-3.8 g/L at 1.0 mM IPTG).
QP_REFERENCE_TEMPERATURE_C = 30.0
QP_REFERENCE_INDUCER_MM = 0.5
QP_GAIN = 1.55
# Soluble share of new product: a sigmoid in production temperature centred just above 30 C,
# because inclusion-body aggregation outruns folding as temperature rises.
# engineering judgement calibrated to §1 (San-Miguel et al. 2013 report a large soluble-yield
# gain at low induction temperature; no opened source gives a soluble-fraction curve).
SOLUBLE_FLOOR = 0.28
SOLUBLE_SPAN = 0.66
SOLUBLE_MIDPOINT_C = 32.0
SOLUBLE_WIDTH_C = 2.1
# Transient collapse of respiratory capacity after induction, and its recovery time.
# source: docs/synthetic-corpus-sources.md §1 (Muhlmann et al. 2017: >= 0.2 mM IPTG gives
# "severe metabolic stress, drastically reduced oxygen transfer rate"); the recovery time
# constant is engineering judgement.
RESPIRATION_DIP_MAX = 1.10
RESPIRATION_DIP_CAP = 0.95
RESPIRATION_DIP_KI_MM = 0.33
RESPIRATION_ONSET_TAU_H = 0.4
RESPIRATION_HOLD_H = 3.0
RESPIRATION_RECOVERY_TAU_H = 3.0


def kla_ceiling_1_per_h(scale_l: float) -> float:
    """Return the oxygen-transfer ceiling for a stirred tank at a nominal scale.

    source: docs/synthetic-corpus-sources.md §1 (kLa 100-400 1/h at 2 L bench, 150-500 1/h at
    250-2,000 L with O2 enrichment; large-scale OTR below bench per Moreno-Cid et al.). The
    2,000 L value sits at the bottom of the band on purpose: it is what makes the scale-up
    ladder show a visibly lower minimum DO instead of four identical runs.
    """
    if scale_l <= 5.0:
        return 420.0
    if scale_l <= 50.0:
        return 380.0
    if scale_l <= 500.0:
        return 300.0
    return 195.0


@dataclass
class EcoliFamily:
    """Specific-rate model for glucose-grown recombinant E. coli."""

    recipe: RunRecipe
    planned: dict[str, Any]
    mu_max_ref: float
    ks: float
    yxs: float
    ms: float
    alpha: float
    beta: float
    qs_crit_ref: float
    burden_sensitivity: float
    feed_start_h: float
    induction_h: float
    qp_factor: float = 1.0
    death_factor: float = 1.0
    x_at_feed_start: float | None = None
    v_at_feed_start: float | None = None
    product_compound: str = "protein"
    biomass_g_per_unit: float = 1.0
    dead_species: str = "lysate"
    hidden_species: frozenset[str] = frozenset({"lysate", "inclusion_bodies"})
    species_compounds: dict[str, str] = field(
        default_factory=lambda: {"lysate": "biomass", "inclusion_bodies": "protein"}
    )

    # Four-parameter Ratkowsky band for E. coli, Tmin 5.6 C and Tmax 47 C.
    # engineering judgement: §1 has no measured 25/30/37 C mu_max series on one strain (that
    # row is flagged EJ there); the band is chosen so mu_max(30 C)/mu_max(37 C) ~ 0.78 and
    # mu_max(25 C)/mu_max(37 C) ~ 0.48, inside the EJ row's 0.30-0.45 and 0.20-0.30 1/h.
    def temperature_factor(self, temp_c: float) -> float:
        """Return mu_max(T)/mu_max(37 C)."""
        return ratkowsky_factor(temp_c, t_min=5.6, t_max=47.0, c=0.22, t_ref=37.0)

    def ph_growth_factor(self, ph: float) -> float:
        """Return mu(pH)/mu(7.0) from an asymmetric bell around the optimum."""
        width = PH_WIDTH_LOW if ph < PH_OPTIMUM else PH_WIDTH_HIGH
        return math.exp(-(((ph - PH_OPTIMUM) / width) ** 2))

    def acetate_ki_g_per_l(self, ph: float) -> float:
        """Return the acetate inhibition constant at this pH (lower pH inhibits more)."""
        undissociated = 1.0 / (1.0 + 10.0 ** (ph - ACETIC_ACID_PKA))
        reference = 1.0 / (1.0 + 10.0 ** (PH_OPTIMUM - ACETIC_ACID_PKA))
        return ACETATE_KI_G_PER_L * reference / max(undissociated, 1e-9)

    def induced(self, time_h: float) -> bool:
        """Return True once the inducer has been added."""
        return time_h >= self.induction_h

    def burden(self, inducer_mm: float, temp_c: float) -> float:
        """Return the fraction of growth capacity kept after induction.

        Growth stress starts above ~0.2 mM IPTG and is stronger at 37 C than at 25-30 C.
        source: docs/synthetic-corpus-sources.md (IPTG saturation 0.05-0.1 mM, stress >= 0.2 mM)
        """
        strength = q10_factor(temp_c, t_ref=37.0, q10=1.5)
        return 1.0 - 0.5 * self.burden_sensitivity * strength * inducer_mm / (0.2 + inducer_mm)

    def respiratory_capacity(self, time_h: float, inducer_mm: float, temp_c: float) -> float:
        """Return the fraction of respiratory capacity kept at this time after induction.

        Induction diverts ribosomes and redox capacity to product synthesis while the feed
        pump keeps delivering glucose at the planned rate, so respiration dips and recovers
        as the culture adapts. The depth scales with inducer and with temperature, which is
        the acetate-after-induction mechanism and the deliberate temperature x inducer
        interaction of the induction DoE.
        """
        if time_h < self.induction_h:
            return 1.0
        strength = q10_factor(temp_c, t_ref=37.0, q10=1.5)
        depth = (
            RESPIRATION_DIP_MAX
            * self.burden_sensitivity
            * strength
            * inducer_mm
            / (RESPIRATION_DIP_KI_MM + inducer_mm)
        )
        elapsed = time_h - self.induction_h
        onset = 1.0 - math.exp(-elapsed / RESPIRATION_ONSET_TAU_H)
        recovery = math.exp(-max(0.0, elapsed - RESPIRATION_HOLD_H) / RESPIRATION_RECOVERY_TAU_H)
        return max(0.05, 1.0 - min(depth, RESPIRATION_DIP_CAP) * onset * recovery)

    def qp_stress(self, inducer_mm: float, temp_c: float) -> float:
        """Return the share of specific productivity left after induction stress.

        High inducer at high temperature costs titer even though it makes more polypeptide:
        stressed cells fold and accumulate less usable product per unit synthesis capacity.
        """
        strength = q10_factor(temp_c, t_ref=37.0, q10=1.8)
        load = inducer_mm / (QP_STRESS_KI_MM + inducer_mm)
        return 1.0 / (1.0 + QP_STRESS_GAIN * self.burden_sensitivity * strength * load)

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates for the current state."""
        s = state.species.get("glucose", 0.0)
        acetate = state.species.get("acetate", 0.0)
        temp_f = self.temperature_factor(state.temp_c)
        inducer = ctx.planned["inducer_mm"] * ctx.calibration["inducer_factor"]
        induced = self.induced(state.time_h)
        burden = self.burden(inducer, state.temp_c) if induced else 1.0
        # Glucose uptake capacity scales with the oxidative mu_max; overflow starts once the
        # specific uptake rate exceeds the maximum respiratory capacity (qs_crit).
        # source: docs/synthetic-corpus-sources.md §1 (Xu, Jahic & Enfors 1999: acetate is
        # excreted once specific glucose uptake exceeds maximum respiratory capacity).
        # Acetate inhibits growth; uptake capacity is reduced with it.
        # source: docs/synthetic-corpus-sources.md §1 (Millard et al. 2021: mu falls
        # monotonically over 10-100 mM acetate)
        acetate_factor = 1.0 / (1.0 + (acetate / self.acetate_ki_g_per_l(state.ph)) ** 2)
        ph_factor = self.ph_growth_factor(state.ph)
        growth_factor = temp_f * ctx.lag_factor * ctx.o2_factor * acetate_factor * ph_factor
        qs_max = (self.mu_max_ref / 0.72) * 1.6 * growth_factor * burden
        capacity = self.respiratory_capacity(state.time_h, inducer, state.temp_c)
        qs_crit = (self.mu_max_ref / 0.72) * 1.3 * temp_f**0.3 * ctx.lag_factor * ctx.o2_factor
        qs_crit *= ph_factor
        qs_crit *= capacity * acetate_factor
        qs = monod(s, qs_max, self.ks)
        qs_ox = min(qs, qs_crit)
        qs_over = max(qs - qs_crit, 0.0)
        mu_from_glucose = max(qs_ox - self.ms, 0.0) * self.yxs + 0.15 * qs_over
        acetate_formed = ACETATE_OVERFLOW_YIELD_G_PER_G * qs_over
        acetate_formed += ACETATE_STRESS_YIELD_G_PER_G * (1.0 - capacity) ** 3 * qs_ox
        # Acetate is co-consumed only as fast as respiration has room for it: a culture over
        # its respiratory ceiling cannot take acetate back up at all, and one still recovering
        # from induction takes it up in proportion to the capacity it has got back.
        # source: docs/synthetic-corpus-sources.md §1 (Millard et al. 2021: the switch to
        # co-consumption sits near 10 mM external acetate)
        q_ac = 0.0
        if qs_over <= 0.0 and acetate > ACETATE_UPTAKE_FLOOR_G_PER_L:
            q_ac = (
                ACETATE_UPTAKE_G_PER_G_H
                * acetate
                / (0.4 + acetate)
                / (1.0 + s / 0.1)
                * ctx.o2_factor
                * burden
                * capacity**2
            )
        mu_from_acetate = 0.35 * q_ac
        mu = mu_from_glucose + mu_from_acetate
        # Product: Luedeking-Piret with saturating inducer, a Q10 on synthesis rate and an
        # induction-stress penalty that grows with inducer and temperature.
        qp_total = 0.0
        if induced:
            f_ind = inducer / (INDUCER_HALF_SATURATION_MM + inducer)
            f_temp = q10_factor(
                state.temp_c, t_ref=QP_REFERENCE_TEMPERATURE_C, q10=QP_SYNTHESIS_Q10
            )
            stress = self.qp_stress(inducer, state.temp_c) / self.qp_stress(
                QP_REFERENCE_INDUCER_MM, QP_REFERENCE_TEMPERATURE_C
            )
            qp_total = (self.alpha * mu + self.beta) * self.qp_factor * QP_GAIN
            qp_total *= f_ind * f_temp * stress
        soluble = self.soluble_fraction(state.temp_c, inducer) if induced else 1.0
        glucose_for_product = qp_total / 0.45
        consumption = {"glucose": qs * state.x + glucose_for_product * state.x}
        if q_ac > 0:
            consumption["acetate"] = q_ac * state.x
        production = {
            "product": qp_total * soluble * state.x,
            "inclusion_bodies": qp_total * (1.0 - soluble) * state.x,
            "acetate": acetate_formed * state.x,
        }
        death = 0.0
        if induced:
            death = (
                0.005
                * (1.0 + 2.0 * inducer / (0.3 + inducer))
                * q10_factor(state.temp_c, t_ref=37.0, q10=2.0)
                * self.death_factor
            )
        # Protons: ammonium assimilation (8.6 mmol H+ per g DCW) plus net acetate.
        proton = 8.6 * mu * state.x + (acetate_formed - q_ac) * state.x / 0.060052
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            proton_mmol_per_l_h=proton,
        )

    def soluble_fraction(self, temp_c: float, inducer_mm: float) -> float:
        """Return the soluble share of new product (inclusion bodies take the rest)."""
        base = SOLUBLE_FLOOR + SOLUBLE_SPAN / (
            1.0 + math.exp((temp_c - SOLUBLE_MIDPOINT_C) / SOLUBLE_WIDTH_C)
        )
        interaction = 0.18 * inducer_mm / (0.3 + inducer_mm) * max(0.0, (temp_c - 30.0) / 7.0)
        return base * (1.0 - interaction)

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """Exponential glucose feed at the feed mu setpoint, capped at the planned g/L/h."""
        if state.time_h < self.feed_start_h:
            return {}
        if self.x_at_feed_start is None:
            self.x_at_feed_start = state.x
            self.v_at_feed_start = state.v
        mu_set = MU_SET_FEED_1_PER_H
        qs_set = mu_set / self.yxs + self.ms
        exponential_g_h = (
            qs_set
            * self.x_at_feed_start
            * self.v_at_feed_start
            * math.exp(mu_set * (state.time_h - self.feed_start_h))
        )
        cap_g_h = ctx.planned["feed_rate_g_l_h"] * state.v
        if self.induced(state.time_h):
            cap_g_h *= POST_INDUCTION_FEED_FRACTION
        ramp = 1.0 - math.exp(-(state.time_h - self.feed_start_h) / FEED_SOFT_START_TAU_H)
        return {"glucose_feed": ramp * min(exponential_g_h, cap_g_h) / GLUCOSE_FEED_G_PER_L}

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """No bolus additions."""
        return {}

    def temperature_setpoint(self, time_h: float, ctx: Context) -> float:
        """Growth temperature until the shift, production temperature afterwards."""
        if time_h >= ctx.planned["temperature_shift_h"]:
            return ctx.planned["production_temperature_c"]
        return ctx.planned["temperature_c"]

    def columns(self, state: State, rates: Rates, ctx: Context) -> dict[str, float]:
        """Return the E. coli specific columns."""
        t = state.time_h
        glucose_consumed_g = (
            self.initial_glucose_g
            + state.delivered_kg.get("glucose", 0.0) * 1000.0
            - state.species.get("glucose", 0.0) * state.v
        )
        biomass_gain_g = state.x * state.v - self.initial_biomass_g
        return {
            "OD 600": state.x * OD_PER_G_DCW,
            "Product (kg)": state.p * state.v / 1000.0,
            "Glucose Delivered (kg)": state.delivered_kg.get("glucose", 0.0),
            "Glucose (g/L)": state.species.get("glucose", 0.0),
            "Dry Cell Weight (g/L)": state.x,
            "Product Concentration (g/L)": state.p,
            "Acetate (g/L)": state.species.get("acetate", 0.0),
            "Productivity (g/L/h)": state.p / t if t > 0 else 0.0,
            "Yield (%)": 100.0 * max(biomass_gain_g, 0.0) / max(glucose_consumed_g, 1e-9),
            "Inclusion Bodies (g/L)": state.species.get("inclusion_bodies", 0.0),
        }

    initial_glucose_g: float = 0.0
    initial_biomass_g: float = 0.0


def simulate_clean(recipe: RunRecipe, *, recombinant: bool = False) -> CleanSimulation:
    """Simulate a coherent E. coli glucose fed-batch run."""
    rng = np.random.default_rng(recipe.seed)
    planned = resolve_planned(recipe, DEFAULTS)
    if planned["temperature_shift_h"] is None:
        planned["temperature_shift_h"] = recipe.induction_h
    clone_mu, clone_qp, clone_burden = CLONES.get(
        planned["clone"],
        (
            label_modifier(planned["clone"], "ecoli-mu", 0.08),
            label_modifier(planned["clone"], "ecoli-qp", 0.25),
            1.0,
        ),
    )
    medium_charge, medium_yield, medium_mu = MEDIA.get(
        planned["medium"],
        (1.0, label_modifier(planned["medium"], "ecoli-yield", 0.05), 1.0),
    )
    medium_glucose = batch_glucose_charge_g_per_l(
        recipe,
        planned,
        clone_mu=clone_mu,
        medium_mu=medium_mu,
        medium_charge=medium_charge,
    )
    # process_development runs carry twice the normal parameter spread plus one deliberate
    # deviation (the feed starts late); underperforming runs lose specific productivity and
    # lyse earlier, so the titer falls for a physical reason rather than by a scalar.
    spread = 2.0 if recipe.anomaly_profile == "process_development" else 1.0
    mu_max = recipe.mu_max_1_per_h * clone_mu * medium_mu * float(rng.normal(1.0, 0.035 * spread))
    yxs = recipe.yxs_g_per_g * medium_yield * float(rng.normal(1.0, 0.025 * spread))
    alpha = recipe.alpha_g_per_g * clone_qp * float(rng.normal(1.0, 0.04 * spread))
    beta = recipe.beta_g_per_g_h * clone_qp * float(rng.normal(1.0, 0.06 * spread))
    qp_factor = 1.0
    death_factor = 1.0
    if recipe.anomaly_profile == "underperforming":
        qp_factor = float(rng.uniform(0.50, 0.70))
        death_factor = float(rng.uniform(2.4, 3.2))
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.2 * spread))
    if recipe.anomaly_profile == "process_development":
        feed_start += 0.7
    induction = recipe.induction_h + float(rng.normal(0.0, 0.15 * spread))
    induction = max(induction, feed_start + 0.5)
    planned_shift_h = planned["temperature_shift_h"]
    planned["temperature_shift_h"] = (
        induction
        if planned["temperature_shift_h"] == recipe.induction_h
        else planned["temperature_shift_h"]
    )
    family = EcoliFamily(
        recipe=recipe,
        planned=planned,
        mu_max_ref=mu_max,
        ks=recipe.ks_g_per_l,
        yxs=yxs,
        ms=recipe.maintenance_g_per_g_h,
        alpha=alpha,
        beta=beta,
        # Critical specific uptake for acetate onset, from mu_crit ~0.35 1/h at Yxs ~0.48.
        # engineering judgement: §1 flags the acetate-onset mu row EJ (~0.35 1/h for B
        # strains); reported for provenance, the live value is derived in `rates`.
        qs_crit_ref=0.75,
        burden_sensitivity=clone_burden,
        feed_start_h=feed_start,
        induction_h=induction,
        qp_factor=qp_factor,
        death_factor=death_factor,
    )
    # The DO cascade has to move faster than the batch OUR doubles or DO parks on its floor;
    # a bench cascade steps agitation over minutes, not hours. Ramping at 0.6 of full cascade
    # travel per hour, the end-of-batch OUR peak dips DO to ~20 % at 2-250 L and ~13 % at
    # 2,000 L (the scale-up ladder finding); at 0.3/h every scale parks under 15 %. The
    # cascade unwinds three times slower than it ramps: symmetric at 0.6/h it throws away the
    # agitation during the starvation gap between batch exhaustion and the feed start, and a
    # fast-growing seed then crashes to 0 % DO when the feed restarts. engineering judgement,
    # tuned 2026-09-13 over ten seeds and the four ladder scales.
    # source: docs/synthetic-corpus-sources.md §1 (Moreno-Cid et al.: cascade order is
    # agitation to max, then air sparge to max, then progressive O2 enrichment)
    # Agitation never drops below half of full speed: a bench fermenter holds a minimum tip
    # speed for mixing, and it is what stops the cascade from unwinding during the short
    # starvation window between batch exhaustion and feed start. engineering judgement.
    tier = scale_tier(recipe.scale_l)
    config = microbial_reactor_config(
        recipe.scale_l,
        planned,
        kla_max_1_per_h=kla_ceiling_1_per_h(recipe.scale_l),
        agitation_min_rpm=0.5 * tier["agitation"][1],
        airflow_min_vvm=1.0,
        airflow_max_vvm=2.0,
        do_output_rate_per_h=0.6,
        do_output_down_rate_per_h=0.2,
    )
    family.initial_glucose_g = medium_glucose * config.initial_volume_l
    family.initial_biomass_g = planned["inoculum_density"] * config.initial_volume_l
    result = run_reactor(
        recipe,
        family,
        config,
        {"glucose_feed": FeedSolution("glucose_feed", {"glucose": GLUCOSE_FEED_G_PER_L}, 1.2)},
        planned=planned,
        rng=rng,
        initial_species={"glucose": medium_glucose, "acetate": 0.0},
        initial_biomass=planned["inoculum_density"],
        initial_custom={},
        lag_h=BATCH_LAG_H,
        sampling_profile="microbial",
        batch_end_h=feed_start,
        event_times_h=(feed_start, induction, planned["temperature_shift_h"]),
    )
    family.initial_biomass_g = result.rows[0]["Dry Cell Weight (g/L)"] * config.initial_volume_l
    rows = result.rows
    final = rows[-1]
    audit = clean_trajectory_carbon_audit(
        rows,
        substrate_columns={"Glucose (g/L)": "glucose", "Acetate (g/L)": "acetate"},
        delivered_columns={"Glucose Delivered (kg)": "glucose"},
        biomass_column="Dry Cell Weight (g/L)",
        biomass_g_per_unit=1.0,
        product_column="Product Concentration (g/L)",
        product_compound="protein",
    )
    depletion = next(
        (r["Time (h)"] for r in rows if r["Glucose (g/L)"] < 0.5 and r["Time (h)"] > 1.0),
        recipe.duration_h,
    )
    growth_rows = [
        r
        for r in reporting_grid_rows(rows, recipe.dt_h)
        if 1.5 <= r["Time (h)"] <= min(depletion, feed_start)
    ]
    fit = fit_exponential_phase(
        [r["Time (h)"] for r in growth_rows],
        [r["Dry Cell Weight (g/L)"] for r in growth_rows],
        min_points=20,
    )
    rq = rq_series(rows)
    feed_phase_rq = [v for t, v in rq if feed_start <= t < induction]
    production_rq = [v for t, v in rq if t >= induction]
    batch_rq = [v for t, v in rq if 2.0 <= t < min(depletion, feed_start)]
    inducer_actual = planned["inducer_mm"] * result.calibration["inducer_factor"]
    # The planned feed rate is the pump ceiling before induction (the pump is deliberately cut
    # back afterwards), so the achieved value is the highest sustained rate the pump reached.
    peak_feed_g_l_h = _peak_feed_rate_g_l_h(rows, feed_start, induction)
    recorded = {
        **result.recorded,
        "inducer_mm": round(inducer_actual, 4),
        "feed_rate_g_l_h": round(peak_feed_g_l_h, 3),
        "inoculum_density": round(rows[0]["Dry Cell Weight (g/L)"], 4),
        "clone": planned["clone"],
        "medium": planned["medium"],
    }
    total_product = final["Product Concentration (g/L)"] + final["Inclusion Bodies (g/L)"]
    signatures = {
        "mu_max_fit_1_per_h": round(fit["mu_1_per_h"], 4),
        "doubling_time_h": round(fit["doubling_time_h"], 3),
        "exponential_phase_r2": round(fit["r2"], 5),
        "exponential_window_h": [round(fit["start_h"], 2), round(fit["end_h"], 2)],
        "lag_h": round(BATCH_LAG_H * result.calibration["lag_factor"], 3),
        "batch_glucose_depletion_h": round(depletion, 2),
        "rq_mean_batch": round(float(np.mean(batch_rq)), 3) if batch_rq else None,
        "rq_mean_feed_phase": round(float(np.mean(feed_phase_rq)), 3) if feed_phase_rq else None,
        "rq_mean_production": round(float(np.mean(production_rq)), 3) if production_rq else None,
        "rq_max_production": round(float(np.max(production_rq)), 3) if production_rq else None,
        "max_acetate_g_per_L": round(max(r["Acetate (g/L)"] for r in rows), 3),
        "acetate_at_induction_g_per_L": round(
            next(r["Acetate (g/L)"] for r in rows if r["Time (h)"] >= induction), 3
        ),
        "soluble_product_fraction": round(
            final["Product Concentration (g/L)"] / max(total_product, 1e-9), 3
        ),
        "peak_our_mmol_per_l_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 2),
        "min_do_percent": round(min(r["DO (%)"] for r in rows if r["Time (h)"] > 2.0), 2),
        "max_co2_offgas_percent": round(max(r["CO2 (%)"] for r in rows), 3),
        "sample_count": len(result.sample_times_h),
    }
    phases = default_phases(recipe, production_start_h=induction, feed_start_h=feed_start)
    events = default_events(
        recipe,
        feed_start_h=feed_start,
        production_start_h=induction,
        production_description="Production induction",
    )
    process = [*PROCESS_METRICS]
    assay = [*ASSAY_METRICS]
    if recombinant:
        process = [*PROCESS_METRICS, "OUR (mmol/L*hr)", "O2 (%)", "CO2 (%)"]
        assay = [*ASSAY_METRICS, "Acetate (g/L)"]
    truth_metrics = {
        "mu_max_observed_1_per_h": round(_observed_mu_max(rows), 4),
        "peak_OUR_mmol_per_L_per_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 3),
        "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
        "Yxs_observed_g_per_g": round(_observed_yield(rows), 4),
        "productivity_g_per_L_per_h": round(final["Productivity (g/L/h)"], 4),
        "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
        "max_acetate_g_per_L": round(max(r["Acetate (g/L)"] for r in rows), 3),
        "total_product_g_per_L": round(total_product, 3),
    }
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "mu_max_1_per_h": round(mu_max, 4),
            "Ks_g_per_L": recipe.ks_g_per_l,
            "Yxs_g_per_g": round(yxs, 4),
            "ms_g_per_g_per_h": recipe.maintenance_g_per_g_h,
            "alpha_g_per_g": round(alpha, 4),
            "beta_g_per_g_per_h": round(beta, 4),
            "qs_crit_g_per_g_per_h": 0.75,
            "feed_start_h": round(feed_start, 3),
            "induction_h": round(induction, 3),
            "mu_set_feed_1_per_h": MU_SET_FEED_1_PER_H,
            "clone_modifiers": [clone_mu, clone_qp, clone_burden],
            "batch_glucose_g_per_L": round(medium_glucose, 3),
            "medium_modifiers": [medium_charge, medium_yield, medium_mu],
            "anomaly_qp_factor": round(qp_factor, 4),
            "anomaly_death_factor": round(death_factor, 4),
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={
            **result.balance,
            "clean_trajectory_carbon_audit": {k: round(v, 6) for k, v in audit.items()},
        },
        phases=phases,
        events=events,
        series_groups=standard_groups(OFFLINE_METRICS, process, assay),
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
            "production_start_h": round(induction, 3),
            "induction_h": round(induction, 3),
        },
        signatures=signatures,
        assay_plan={
            "Product Concentration (g/L)": {"from_h": recipe.induction_h},
            "Product (kg)": {"from_h": recipe.induction_h},
            "Productivity (g/L/h)": {"from_h": recipe.induction_h},
        },
    )


def _peak_feed_rate_g_l_h(
    rows: list[dict[str, float]],
    feed_start_h: float,
    induction_h: float,
    window_h: float = 1.0,
) -> float:
    """Return the highest sustained glucose feed rate (g/L/h) before induction."""
    window = [r for r in rows if feed_start_h <= r["Time (h)"] <= induction_h]
    times = np.array([row["Time (h)"] for row in window])
    volumes = np.array([row["Vessel Volume (L)"] for row in window])
    best = 0.0
    for index, start in enumerate(window):
        endpoints = np.flatnonzero(~(times[index + 1 :] - start["Time (h)"] < window_h))
        if not len(endpoints):
            continue
        row = window[index + 1 + endpoints[0]]
        span_h = row["Time (h)"] - start["Time (h)"]
        delivered_g = (row["Glucose Delivered (kg)"] - start["Glucose Delivered (kg)"]) * 1000.0
        values = volumes[(start["Time (h)"] <= times) & (times <= row["Time (h)"])]
        volume_l = float(np.mean(values)) if len(values) else 0.0
        best = max(best, delivered_g / span_h / max(volume_l, 1e-9))
    return best


def _clean_trajectory_carbon_audit(rows: list[dict[str, float]]) -> dict[str, float]:
    """Recompute carbon closure from emitted E. coli trajectory columns."""
    return clean_trajectory_carbon_audit(
        rows,
        substrate_columns={"Glucose (g/L)": "glucose", "Acetate (g/L)": "acetate"},
        delivered_columns={"Glucose Delivered (kg)": "glucose"},
        biomass_column="Dry Cell Weight (g/L)",
        biomass_g_per_unit=1.0,
        product_column="Product Concentration (g/L)",
        product_compound="protein",
    )


def _observed_yield(rows: list[dict[str, float]]) -> float:
    """Return biomass gained per glucose consumed from the emitted columns."""
    first, final = rows[0], rows[-1]
    consumed = (
        first["Glucose (g/L)"] * first["Vessel Volume (L)"]
        + final["Glucose Delivered (kg)"] * 1000.0
        - final["Glucose (g/L)"] * final["Vessel Volume (L)"]
    )
    gained = (
        final["Dry Cell Weight (g/L)"] * final["Vessel Volume (L)"]
        - first["Dry Cell Weight (g/L)"] * first["Vessel Volume (L)"]
    )
    return gained / max(consumed, 1e-9)


def _observed_mu_max(rows: list[dict[str, float]]) -> float:
    """Estimate max growth rate from adjacent biomass samples."""
    rates: list[float] = []
    previous = rows[0]
    for row in rows[1:]:
        dt_h = row["Time (h)"] - previous["Time (h)"]
        previous_x = previous["Dry Cell Weight (g/L)"]
        current_x = row["Dry Cell Weight (g/L)"]
        if dt_h > 0 and previous_x > 0 and current_x > previous_x:
            rates.append((math.log(current_x) - math.log(previous_x)) / dt_h)
        previous = row
    return max(rates) if rates else 0.0
