"""Komagataella phaffii (Pichia pastoris) glycerol-to-methanol process on the mechanistic core.

Four regimes follow one another and every transition is caused by the state, not by the clock:
a glycerol batch grown at mu_max until the charge is exhausted (the DO spike), a growth-limited
glycerol fed-batch at a constant operator-set rate, a short glycerol starvation, and a methanol
induction under a methanol-concentration controller. Methanol can only be metabolised through
alcohol oxidase, so an AOX1 adaptation state gates both uptake and product formation: methanol
accumulates transiently while it rises, which is the adaptation signature. Growth on methanol
follows Haldane kinetics with an explicit toxicity term above the 3.65 g/L inhibition threshold,
product is secreted in proportion to methanol turnover, and dying cells release proteases that
degrade it. The methanol pump also carries a DO trim: when oxygen transfer is the ceiling the
feed comes back before the cascade gives up, which is how the process is really run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.core import (
    Context,
    FeedSolution,
    Rates,
    State,
    biomass_yields,
    clean_trajectory_carbon_audit,
    fit_exponential_phase,
    haldane,
    label_modifier,
    microbial_reactor_config,
    q10_factor,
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

OFFLINE_METRICS = ["OD 600", "Dry Cell Weight (g/L)", "Product Concentration (g/L)"]
PROCESS_METRICS = [
    "DO (%)",
    "Glycerol Delivered (kg)",
    "Methanol Delivered (kg)",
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
    "Glycerol (g/L)",
    "Methanol (g/L)",
    "Foam Proxy",
    "Productivity (g/L/h)",
    "Yield (%)",
]

DEFAULTS: dict[str, Any] = {
    # Glycerol-phase setpoint; production setpoint applies from the shift at methanol start.
    "temperature_c": 30.0,
    "production_temperature_c": 25.0,
    "temperature_shift_h": None,  # resolved to the methanol start
    # Induction-phase methanol control target.
    # source: docs/synthetic-corpus-sources.md §3 (setpoints used in practice 0.3-5 g/L)
    "methanol_setpoint_g_l": 2.0,
    # Constant glycerol feed rate through the glycerol fed-batch. engineering judgement
    "feed_rate_g_l_h": 1.3,
    # source: docs/synthetic-corpus-sources.md §3 (Invitrogen 2002: pH 5.0 on 28 % NH4OH)
    "ph_setpoint": 5.0,
    # source: docs/synthetic-corpus-sources.md §3 (Invitrogen 2002: DO > 20 % air saturation)
    "do_setpoint_percent": 30.0,
    # Seed density sized so the glycerol batch ends just before the scheduled feed start.
    # engineering judgement
    "inoculum_density": 2.2,
    "clone": "parent",
    "medium": "M1",
}

# Clone modifiers: (glycerol mu factor, qP factor, methanol tolerance factor). The tolerance
# factor scales the inhibition threshold S_crit. engineering judgement
CLONES: dict[str, tuple[float, float, float]] = {
    "parent": (1.0, 1.0, 1.0),
    "A": (1.01, 1.30, 1.05),
    "B": (0.98, 1.18, 1.0),
    "C": (1.0, 1.06, 0.95),
    "D": (0.95, 0.82, 1.1),
    "E": (1.04, 0.94, 0.98),
    "F": (0.90, 0.70, 0.9),
}
# Medium modifiers: (batch glycerol charge g/L, glycerol yield factor). The charge stays at or
# below the 4 % w/v toxicity maximum.
# source: docs/synthetic-corpus-sources.md §3 (Invitrogen 2002 p.5, 40 g/L maximum)
MEDIA: dict[str, tuple[float, float]] = {
    "M1": (40.0, 1.0),
    "M2": (36.0, 1.03),
    "M3": (44.0, 0.97),
}

# Per-program phenotype settings. FP-KOM-512 is the Mut^S strain: slower on methanol, slower to
# adapt, and started from a lighter seed because its glycerol batch has two more hours to run.
# source: docs/synthetic-corpus-sources.md §3 (Mut^S mu_max 0.011-0.035 1/h)
MUT_PLUS: dict[str, Any] = {
    "phenotype": "Mut+",
    "inoculum_density": 2.2,
    "mu_max_methanol_1_per_h": 0.030,
    "adaptation_tau_h": 1.0,
    "methanol_start_rate_g_l_h": 0.60,
}
PROGRAM_SETTINGS: dict[str, dict[str, Any]] = {
    "FP-KOM-512": {
        "phenotype": "MutS",
        "inoculum_density": 1.30,
        "mu_max_methanol_1_per_h": 0.014,
        "adaptation_tau_h": 2.0,
        "methanol_start_rate_g_l_h": 0.30,
    },
}

# source: docs/synthetic-corpus-sources.md §3 (mu_max 0.24 +- 0.01 1/h on glycerol, Mut+)
MU_MAX_GLYCEROL_1_PER_H = 0.250
# source: docs/synthetic-corpus-sources.md §3 (Yxs 0.61-0.67 g/g on glycerol)
YXS_GLYCEROL_G_PER_G = 0.61
# source: docs/synthetic-corpus-sources.md §3 (Yxs 0.38-0.46 g/g on methanol)
YXS_METHANOL_G_PER_G = 0.40
# Chemostat maintenance is 0.07 g/g/h on glycerol in flask work and 0.014 g/g/h on methanol; the
# glycerol value is taken at the low end because the fed-batch runs at low mu. engineering judgement
MS_GLYCEROL_G_PER_G_H = 0.020
# source: docs/synthetic-corpus-sources.md §3 (ms 0.014 g/g/h on methanol)
MS_METHANOL_G_PER_G_H = 0.014
KS_GLYCEROL_G_PER_L = 0.20  # engineering judgement (glycerol Ks is well below 1 g/L)
KS_METHANOL_G_PER_L = 0.50  # engineering judgement
KI_METHANOL_G_PER_L = 18.0  # Haldane inhibition constant; optimum at sqrt(Ks*Ki) = 3.0 g/L
# source: docs/synthetic-corpus-sources.md §3 (Zhang 2000: S_crit 3.65 g/L)
METHANOL_S_CRIT_G_PER_L = 3.65
# Secreted product per gram of methanol diverted to it (theoretical ceiling ~1.0 g/g from the
# electron balance). engineering judgement
YPS_PRODUCT_PER_METHANOL_G_PER_G = 0.30
# Product formed per gram of methanol turned over by an adapted cell. engineering judgement
QP_PER_METHANOL_G_PER_G = 0.020

GLYCEROL_FEED_G_PER_L = 500.0  # 50 % w/v glycerol + PTM1. source: §3 (Invitrogen 2002 p.5)
METHANOL_FEED_G_PER_L = 792.0  # neat methanol + PTM1, density 0.792 kg/L
BATCH_LAG_H = 1.5  # engineering judgement
GLYCEROL_STARVATION_H = 0.5  # short starvation before methanol. source: §3 (Invitrogen 2002 p.6)
METHANOL_CONTROL_INTERVAL_H = 0.25
METHANOL_CONTROL_GAIN = 4.0  # g/L/h of extra pump output per g/L of control error
METHANOL_PUMP_MAX_G_PER_L_H = 12.0
# The starting methanol rate is held before the controller is allowed to ramp it.
# source: docs/synthetic-corpus-sources.md §3 (Invitrogen 2002 p.6, hold >= 1 h)
METHANOL_HOLD_H = 1.5
# DO-stat trim on the methanol pump: first-order in the DO error. engineering judgement
DO_TRIM_BAND_PERCENT = 3.0
DO_RESPONSE_TAU_H = 0.2
METHANOL_TRIM_MIN = 0.10
METHANOL_RAMP_FRACTION = 0.15
OD_PER_G_DCW = 1.0 / 0.38  # engineering judgement (pre-port calibration kept)
AMMONIA_MMOL_PER_G_DCW = 8.6  # ammonium assimilation proton load. engineering judgement


@dataclass
class PichiaFamily:
    """Specific-rate model for a Komagataella phaffii glycerol/methanol fed-batch."""

    planned: dict[str, Any]
    mu_max_glycerol: float
    mu_max_methanol: float
    yxs_glycerol: float
    yxs_methanol: float
    qp_per_methanol: float
    s_crit: float
    adaptation_tau_h: float
    protease_k_l_per_g_h: float
    feed_start_h: float
    glycerol_stop_h: float
    methanol_start_h: float
    methanol_start_rate_g_l_h: float
    death_base_1_per_h: float
    meoh_pump_g_l_h: float = 0.0
    last_methanol_uptake_g_l_h: float = 0.0
    meoh_trim: float = 1.0
    next_control_h: float = -1.0
    antifoam_last_h: float = -99.0
    antifoam_shots: int = 0
    initial_glycerol_g: float = 0.0
    initial_biomass_g: float = 0.0
    product_compound: str = "protein"
    biomass_g_per_unit: float = 1.0
    biomass_amount_unit: str = "g"
    dead_species: str = "lysate"
    hidden_species: frozenset[str] = frozenset({"lysate", "peptides"})
    species_compounds: dict[str, str] = field(
        default_factory=lambda: {"lysate": "biomass", "peptides": "protein"}
    )

    def temperature_factor(self, temp_c: float) -> float:
        """Return mu(T)/mu(30 C) from a Ratkowsky band for Pichia (Tmin 3 C, Tmax 42 C).

        engineering judgement fitted to the 30 C growth optimum and the 12-25 C
        temperature-limited fed-batch band of docs/synthetic-corpus-sources.md §3.
        """
        return ratkowsky_factor(temp_c, t_min=3.0, t_max=42.0, c=0.28, t_ref=30.0)

    def toxicity_factor(self, methanol: float) -> float:
        """Return the growth capacity kept above the methanol inhibition threshold.

        Below S_crit growth is methanol-limited; above it the culture is methanol-inhibited,
        the biomass yield falls and maintenance rises.
        source: docs/synthetic-corpus-sources.md §3 (Zhang et al. 2000, S_crit 3.65 g/L)
        """
        excess = max(methanol - self.s_crit, 0.0)
        return 1.0 / (1.0 + (excess / 0.6) ** 2)

    def qp_temperature_factor(self, temp_c: float) -> float:
        """Return qP(T)/qP(28 C): specific AOX activity rises as the temperature falls.

        source: docs/synthetic-corpus-sources.md §3 (Jahic et al. 2003, 3.5x specific AOX
        activity in the temperature-limited fed-batch)
        """
        return max(0.85, min(1.25, 1.0 + 0.030 * (28.0 - temp_c)))

    def protease_factor(self, temp_c: float, ph: float) -> float:
        """Return the proteolysis rate factor for the current temperature and pH.

        Degradation roughly doubles per 10 C and rises with pH; lowering pH suppresses the
        neutral proteases.
        source: docs/synthetic-corpus-sources.md §3 (Jahic et al. 2003; Schipperus et al. 2009)
        """
        return q10_factor(temp_c, t_ref=25.0, q10=3.0) * max(0.3, 1.0 + 0.8 * (ph - 5.0))

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates for the current state."""
        glycerol = state.species.get("glycerol", 0.0)
        methanol = state.species.get("methanol", 0.0)
        lysate = state.species.get("lysate", 0.0)
        aox = state.custom.get("aox", 0.0)
        temp_f = self.temperature_factor(state.temp_c)
        # The culture responds to dissolved oxygen through a short mixing lag rather than to
        # the instantaneous probe reading, which is what keeps a high-density broth from
        # chattering between full respiration and none. engineering judgement
        do_lag = state.custom.get("do_lag", state.do_percent)
        shared = temp_f * ctx.lag_factor * do_lag / (0.8 + do_lag)
        # --- glycerol: Monod growth, no product (AOX1 is repressed while glycerol is present) ---
        mu_glycerol = self.mu_max_glycerol * shared * glycerol / (KS_GLYCEROL_G_PER_L + glycerol)
        q_glycerol = mu_glycerol / self.yxs_glycerol + MS_GLYCEROL_G_PER_G_H * (
            glycerol / (KS_GLYCEROL_G_PER_L + glycerol)
        )
        # --- methanol: Haldane growth gated by AOX1 adaptation, toxic above S_crit ---
        toxicity = self.toxicity_factor(methanol)
        mu_methanol = haldane(
            methanol, self.mu_max_methanol, KS_METHANOL_G_PER_L, KI_METHANOL_G_PER_L
        )
        # Glycerol represses AOX1, so methanol is only metabolised once glycerol is gone.
        repression = KS_GLYCEROL_G_PER_L / (KS_GLYCEROL_G_PER_L + glycerol)
        mu_methanol *= shared * toxicity * aox * repression
        excess = max(methanol - self.s_crit, 0.0)
        ms_methanol = MS_METHANOL_G_PER_G_H * (1.0 + 1.2 * excess) * aox * repression
        q_methanol = mu_methanol / self.yxs_methanol + ms_methanol
        # --- secreted product: proportional to methanol turnover once AOX1 is expressed ---
        qp = (
            self.qp_per_methanol
            * q_methanol
            * aox**2
            * toxicity
            * self.qp_temperature_factor(state.temp_c)
        )
        methanol_for_product = qp / YPS_PRODUCT_PER_METHANOL_G_PER_G
        degradation = (
            self.protease_k_l_per_g_h
            * lysate
            * state.p
            * self.protease_factor(state.temp_c, state.ph)
        )
        degradation = min(degradation, state.p / max(4.0 * ctx.dt_h, 1e-9))
        mu = mu_glycerol + mu_methanol
        # --- death: baseline (thermal), methanol toxicity, and carbon starvation ---
        # A 30 C induction leaves ~12 % dead cells against ~4 % in a temperature-limited
        # fed-batch, so the baseline death rate carries a strong temperature dependence.
        # source: docs/synthetic-corpus-sources.md §3 (Jahic et al. 2003)
        death = self.death_base_1_per_h * q10_factor(state.temp_c, t_ref=25.0, q10=3.0)
        death += 0.0015 * excess**2
        if glycerol < 0.02 and methanol < 0.02:
            death += 0.004
        consumption: dict[str, float] = {}
        if q_glycerol > 0.0:
            consumption["glycerol"] = q_glycerol * state.x
        total_methanol = q_methanol + methanol_for_product
        # The controller feeds forward on the uptake it just measured.
        self.last_methanol_uptake_g_l_h = total_methanol * state.x
        if total_methanol > 0.0:
            consumption["methanol"] = total_methanol * state.x
        production = {
            "product": qp * state.x - degradation,
            "peptides": degradation,
        }
        proton = AMMONIA_MMOL_PER_G_DCW * mu * state.x
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            degradation={"product": degradation},
            proton_mmol_per_l_h=proton,
            kla_factor=self.kla_factor(state),
            custom={
                "aox": (methanol / (0.10 + methanol) - aox) / self.adaptation_tau_h
                if state.time_h >= self.methanol_start_h
                else 0.0,
                "foam": self.foam_rate(state, ctx),
                "do_lag": (state.do_percent - do_lag) / DO_RESPONSE_TAU_H,
            },
        )

    def kla_factor(self, state: State) -> float:
        """Return the kLa derating from broth viscosity at high cell density.

        A 100 g/L Pichia broth is visibly viscous; the derating is mild and monotonic.
        engineering judgement
        """
        return 1.0 / (1.0 + 0.0022 * state.x)

    def foam_rate(self, state: State, ctx: Context) -> float:
        """Return the rate of change of the foam proxy, including antifoam shots.

        Foam builds with cell density, secreted protein and gas flow, and is knocked down by an
        antifoam shot when it passes the probe trip point. engineering judgement
        """
        foam = state.custom.get("foam", 0.0)
        if foam > 0.45 and state.time_h - self.antifoam_last_h > 4.0:
            self.antifoam_last_h = state.time_h
            self.antifoam_shots += 1
            return -0.30 / ctx.dt_h
        target = min(
            0.85,
            0.05 + 0.0030 * state.x + 0.06 * state.p + 0.22 * max(state.airflow_vvm - 0.5, 0.0),
        )
        return 0.35 * (target - foam)

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """Return the glycerol and methanol pump rates (L/h) for this step."""
        out: dict[str, float] = {}
        time_h = state.time_h
        if self.feed_start_h <= time_h < self.glycerol_stop_h:
            rate_g_h = ctx.planned["feed_rate_g_l_h"] * state.v
            out["glycerol_feed"] = rate_g_h / GLYCEROL_FEED_G_PER_L
        if time_h + 1e-9 >= self.methanol_start_h:
            self._step_methanol_controller(state, ctx)
            rate_g_h = self.meoh_pump_g_l_h * self.meoh_trim * state.v
            out["methanol_feed"] = rate_g_h / METHANOL_FEED_G_PER_L
        return out

    def _step_methanol_controller(self, state: State, ctx: Context) -> None:
        """Advance the methanol concentration controller and its DO trim on the control grid.

        The pump holds the protocol start rate through the adaptation window, then tracks the
        culture's own methanol uptake plus a proportional trim toward the concentration
        setpoint, moving in slew-limited steps. Holding the output between control updates is
        what makes the feed structure visible in the delivered-mass trace. The DO trim is the
        oxygen-transfer override: when the cascade is losing the DO setpoint the feed comes
        back before the cascade gives up.
        """
        if self.next_control_h < 0.0:
            # The protocol start rate is scaled down for a low target so the adaptation
            # transient does not overshoot it. engineering judgement
            setpoint = ctx.planned["methanol_setpoint_g_l"]
            self.meoh_pump_g_l_h = self.methanol_start_rate_g_l_h * max(
                0.5, min(1.0, setpoint / 2.0)
            )
            self.next_control_h = self.methanol_start_h + METHANOL_HOLD_H
            return
        if state.time_h + 1e-9 < self.next_control_h:
            return
        self.next_control_h += METHANOL_CONTROL_INTERVAL_H
        # DO-stat override: pull the feed back while the cascade is losing the DO setpoint,
        # and release it again once the cascade has headroom.
        do_error = state.do_filtered - ctx.planned["do_setpoint_percent"]
        if do_error < -DO_TRIM_BAND_PERCENT or (state.controller_u > 0.99 and do_error < 0.0):
            self.meoh_trim = max(METHANOL_TRIM_MIN, self.meoh_trim * 0.96)
        elif state.controller_u < 0.9:
            self.meoh_trim = min(1.0, self.meoh_trim * 1.03)
        error = ctx.planned["methanol_setpoint_g_l"] - state.species.get("methanol", 0.0)
        target = self.last_methanol_uptake_g_l_h + METHANOL_CONTROL_GAIN * error
        slew = METHANOL_RAMP_FRACTION * self.meoh_pump_g_l_h + 0.05
        move = max(-4.0 * slew, min(slew, target - self.meoh_pump_g_l_h))
        self.meoh_pump_g_l_h = min(
            METHANOL_PUMP_MAX_G_PER_L_H, max(0.0, self.meoh_pump_g_l_h + move)
        )

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """No bolus additions."""
        return {}

    def temperature_setpoint(self, time_h: float, ctx: Context) -> float:
        """Glycerol-phase temperature until the shift, production temperature afterwards."""
        if time_h >= ctx.planned["temperature_shift_h"]:
            return ctx.planned["production_temperature_c"]
        return ctx.planned["temperature_c"]

    def columns(self, state: State, rates: Rates, ctx: Context) -> dict[str, float]:
        """Return the Pichia specific columns."""
        time_h = state.time_h
        delivered_g = (
            state.delivered_kg.get("glycerol", 0.0) + state.delivered_kg.get("methanol", 0.0)
        ) * 1000.0
        residual_g = (
            state.species.get("glycerol", 0.0) + state.species.get("methanol", 0.0)
        ) * state.v
        consumed_g = self.initial_glycerol_g + delivered_g - residual_g
        biomass_gain_g = state.x * state.v - self.initial_biomass_g
        return {
            "OD 600": state.x * OD_PER_G_DCW,
            "Dry Cell Weight (g/L)": state.x,
            "Product Concentration (g/L)": state.p,
            "Glycerol (g/L)": state.species.get("glycerol", 0.0),
            "Methanol (g/L)": state.species.get("methanol", 0.0),
            "Glycerol Delivered (kg)": state.delivered_kg.get("glycerol", 0.0),
            "Methanol Delivered (kg)": state.delivered_kg.get("methanol", 0.0),
            "Foam Proxy": max(state.custom.get("foam", 0.0), 0.0),
            "Productivity (g/L/h)": state.p / time_h if time_h > 0 else 0.0,
            "Yield (%)": 100.0 * max(biomass_gain_g, 0.0) / consumed_g if consumed_g > 1.0 else 0.0,
            "AOX1 Induction": state.custom.get("aox", 0.0),
        }


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate a glycerol batch, glycerol fed-batch and methanol induction."""
    rng = np.random.default_rng(recipe.seed)
    program = PROGRAM_SETTINGS.get(recipe.program or "", MUT_PLUS)
    defaults = {**DEFAULTS, "inoculum_density": program["inoculum_density"]}
    planned = resolve_planned(recipe, defaults)
    spread = 2.0 if recipe.anomaly_profile == "process_development" else 1.0
    clone_mu, clone_qp, clone_tolerance = CLONES.get(
        planned["clone"],
        (
            label_modifier(planned["clone"], "pichia-mu", 0.06),
            label_modifier(planned["clone"], "pichia-qp", 0.25),
            label_modifier(planned["clone"], "pichia-tol", 0.08),
        ),
    )
    glycerol_charge, medium_yield = MEDIA.get(
        planned["medium"],
        (40.0 * label_modifier(planned["medium"], "pichia-glycerol", 0.10), 1.0),
    )
    mu_max_glycerol = MU_MAX_GLYCEROL_1_PER_H * clone_mu * float(rng.normal(1.0, 0.035 * spread))
    mu_max_methanol = program["mu_max_methanol_1_per_h"] * float(rng.normal(1.0, 0.035 * spread))
    yxs_glycerol = YXS_GLYCEROL_G_PER_G * medium_yield * float(rng.normal(1.0, 0.025 * spread))
    yxs_methanol = YXS_METHANOL_G_PER_G * float(rng.normal(1.0, 0.03 * spread))
    qp_per_methanol = QP_PER_METHANOL_G_PER_G * clone_qp * float(rng.normal(1.0, 0.04 * spread))
    protease_k = 0.0016 * float(rng.normal(1.0, 0.07 * spread))
    death_base = 0.0010 * float(rng.normal(1.0, 0.07 * spread))
    if recipe.anomaly_profile == "underperforming":
        # A partially silenced AOX1 cassette: less product per gram of methanol, and the
        # weakened population lyses sooner, so proteases take more of what is made.
        qp_per_methanol *= float(rng.uniform(0.58, 0.76))
        death_base *= 1.8
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.2 * spread))
    if recipe.anomaly_profile == "process_development":
        feed_start += 2.0  # deliberate deviation: the glycerol feed was started late
    methanol_start = recipe.induction_h + float(rng.normal(0.0, 0.25 * spread))
    glycerol_stop = max(feed_start, methanol_start - GLYCEROL_STARVATION_H)
    planned_shift_h = planned["temperature_shift_h"]
    if planned_shift_h is None:
        planned_shift_h = recipe.induction_h
    if planned["temperature_shift_h"] is None:
        planned["temperature_shift_h"] = round(methanol_start, 3)
    family = PichiaFamily(
        planned=planned,
        mu_max_glycerol=mu_max_glycerol,
        mu_max_methanol=mu_max_methanol,
        yxs_glycerol=yxs_glycerol,
        yxs_methanol=yxs_methanol,
        qp_per_methanol=qp_per_methanol,
        s_crit=METHANOL_S_CRIT_G_PER_L * clone_tolerance,
        adaptation_tau_h=program["adaptation_tau_h"],
        protease_k_l_per_g_h=protease_k,
        feed_start_h=feed_start,
        glycerol_stop_h=glycerol_stop,
        methanol_start_h=methanol_start,
        methanol_start_rate_g_l_h=program["methanol_start_rate_g_l_h"],
        death_base_1_per_h=death_base,
    )
    config = microbial_reactor_config(
        recipe.scale_l,
        planned,
        buffer_capacity_mmol_per_l_ph=20.0,
        base_molarity=14.8,  # 28 % NH4OH. source: docs/synthetic-corpus-sources.md §3
        airflow_min_vvm=0.4,
        airflow_max_vvm=1.2,
        # Preserve transfer capacity through starvation before methanol demand returns.
        do_probe_tau_h=0.05,
        do_output_rate_per_h=0.3,
        do_output_down_rate_per_h=0.005,
    )
    family.initial_glycerol_g = glycerol_charge * config.initial_volume_l
    family.initial_biomass_g = planned["inoculum_density"] * config.initial_volume_l
    control_times = []
    control_h = methanol_start + METHANOL_HOLD_H
    while control_h < recipe.duration_h:
        control_times.append(control_h)
        control_h += METHANOL_CONTROL_INTERVAL_H
    result = run_reactor(
        recipe,
        family,
        config,
        {
            "glycerol_feed": FeedSolution(
                "glycerol_feed", {"glycerol": GLYCEROL_FEED_G_PER_L}, 1.13
            ),
            "methanol_feed": FeedSolution(
                "methanol_feed", {"methanol": METHANOL_FEED_G_PER_L}, 0.792
            ),
        },
        planned=planned,
        rng=rng,
        initial_species={
            "glycerol": glycerol_charge,
            "methanol": 0.0,
            "lysate": 0.0,
            "peptides": 0.0,
        },
        initial_biomass=planned["inoculum_density"],
        initial_custom={"aox": 0.0, "foam": 0.05, "do_lag": 100.0},
        lag_h=BATCH_LAG_H,
        sampling_profile="methanol_induction",
        batch_end_h=feed_start,
        event_times_h=(
            feed_start,
            glycerol_stop,
            methanol_start,
            planned["temperature_shift_h"],
            *control_times,
        ),
    )
    rows = result.rows
    final = rows[-1]
    audit = clean_trajectory_carbon_audit(
        rows,
        substrate_columns={"Glycerol (g/L)": "glycerol", "Methanol (g/L)": "methanol"},
        delivered_columns={
            "Glycerol Delivered (kg)": "glycerol",
            "Methanol Delivered (kg)": "methanol",
        },
        biomass_column="Dry Cell Weight (g/L)",
        biomass_g_per_unit=1.0,
        product_column="Product Concentration (g/L)",
        product_compound="protein",
    )
    depletion = next(
        (r["Time (h)"] for r in rows if r["Glycerol (g/L)"] < 0.5 and r["Time (h)"] > 1.0),
        recipe.duration_h,
    )
    batch_rows = [
        r
        for r in reporting_grid_rows(rows, recipe.dt_h)
        if 1.0 <= r["Time (h)"] <= min(depletion, feed_start)
    ]
    fit = fit_exponential_phase(
        [r["Time (h)"] for r in batch_rows],
        [r["Dry Cell Weight (g/L)"] for r in batch_rows],
        min_points=20,
    )
    adaptation = next(
        (
            r["Time (h)"] - methanol_start
            for r in rows
            if r["Time (h)"] >= methanol_start and r["AOX1 Induction"] >= 0.75
        ),
        recipe.duration_h - methanol_start,
    )
    induction_rows = [r for r in rows if r["Time (h)"] >= methanol_start]
    methanol_values = [r["Methanol (g/L)"] for r in induction_rows] or [0.0]
    controlled_rows = [r for r in rows if r["Time (h)"] >= methanol_start + adaptation]
    controlled_methanol = [r["Methanol (g/L)"] for r in controlled_rows] or methanol_values
    rq = rq_series(rows)
    rq_batch = [v for t, v in rq if 2.0 <= t < depletion]
    rq_glycerol = [v for t, v in rq if t < glycerol_stop]
    rq_fed_batch = [v for t, v in rq if feed_start <= t < glycerol_stop]
    rq_methanol = [v for t, v in rq if t >= methanol_start + adaptation]
    glycerol_feed_rows = [r for r in rows if feed_start <= r["Time (h)"] <= glycerol_stop]
    mean_feed_g_l_h = 0.0
    if len(glycerol_feed_rows) > 1:
        delivered = (
            glycerol_feed_rows[-1]["Glycerol Delivered (kg)"]
            - glycerol_feed_rows[0]["Glycerol Delivered (kg)"]
        ) * 1000.0
        span_h = glycerol_feed_rows[-1]["Time (h)"] - glycerol_feed_rows[0]["Time (h)"]
        mean_volume = window_mean(rows, "Vessel Volume (L)", feed_start, glycerol_stop)
        mean_feed_g_l_h = delivered / max(span_h, 1e-9) / max(mean_volume, 1e-9)
    recorded = {
        **result.recorded,
        "methanol_setpoint_g_l": round(float(np.mean(controlled_methanol)), 3),
        "feed_rate_g_l_h": round(mean_feed_g_l_h, 3),
        "inoculum_density": round(rows[0]["Dry Cell Weight (g/L)"], 4),
        "clone": planned["clone"],
        "medium": planned["medium"],
    }
    product_at_induction = next(
        (r["Product Concentration (g/L)"] for r in rows if r["Time (h)"] >= methanol_start), 0.0
    )
    signatures = {
        "mu_max_fit_1_per_h": round(fit["mu_1_per_h"], 4),
        "doubling_time_h": round(fit["doubling_time_h"], 3),
        "exponential_phase_r2": round(fit["r2"], 5),
        "exponential_window_h": [round(fit["start_h"], 2), round(fit["end_h"], 2)],
        "lag_h": round(BATCH_LAG_H * result.calibration["lag_factor"], 3),
        "glycerol_depletion_h": round(depletion, 2),
        "methanol_adaptation_h": round(adaptation, 2),
        "mean_methanol_g_per_L": round(float(np.mean(controlled_methanol)), 3),
        "max_methanol_g_per_L": round(max(methanol_values), 3),
        "product_at_induction_g_per_L": round(product_at_induction, 4),
        "rq_mean_glycerol": round(float(np.mean(rq_glycerol)), 3) if rq_glycerol else None,
        "rq_mean_glycerol_batch": round(float(np.mean(rq_batch)), 3) if rq_batch else None,
        "rq_mean_glycerol_fed_batch": (
            round(float(np.mean(rq_fed_batch)), 3) if rq_fed_batch else None
        ),
        "rq_mean_methanol": round(float(np.mean(rq_methanol)), 3) if rq_methanol else None,
        "peak_our_mmol_per_l_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 2),
        "min_do_percent": round(min(r["DO (%)"] for r in rows if r["Time (h)"] > 2.0), 2),
        "max_co2_offgas_percent": round(max(r["CO2 (%)"] for r in rows), 3),
        "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 2),
        "antifoam_shots": family.antifoam_shots,
        "sample_count": len(result.sample_times_h),
    }
    truth_metrics = {
        "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
        "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
        "max_methanol_g_per_L": round(max(methanol_values), 3),
        "max_foam_proxy": round(max(r["Foam Proxy"] for r in rows), 3),
        "mean_methanol_g_per_L": round(float(np.mean(controlled_methanol)), 3),
        "productivity_g_per_L_per_h": round(final["Productivity (g/L/h)"], 4),
        "degraded_product_g_per_L": round(result.state.species.get("peptides", 0.0), 3),
        "total_methanol_delivered_kg": round(final["Methanol Delivered (kg)"], 4),
        **biomass_yields(result.balance["species_ledger"], ("glycerol", "methanol")),
    }
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "phenotype": program["phenotype"],
            "mu_max_glycerol_1_per_h": round(mu_max_glycerol, 4),
            "mu_max_methanol_1_per_h": round(mu_max_methanol, 4),
            "Yxs_glycerol_g_per_g": round(yxs_glycerol, 4),
            "Yxs_methanol_g_per_g": round(yxs_methanol, 4),
            "ms_glycerol_g_per_g_per_h": MS_GLYCEROL_G_PER_G_H,
            "ms_methanol_g_per_g_per_h": MS_METHANOL_G_PER_G_H,
            "Ks_glycerol_g_per_L": KS_GLYCEROL_G_PER_L,
            "Ks_methanol_g_per_L": KS_METHANOL_G_PER_L,
            "Ki_methanol_g_per_L": KI_METHANOL_G_PER_L,
            "S_crit_methanol_g_per_L": round(METHANOL_S_CRIT_G_PER_L * clone_tolerance, 3),
            "qp_per_methanol_g_per_g": round(qp_per_methanol, 4),
            "protease_k_L_per_g_per_h": round(protease_k, 6),
            "death_base_1_per_h": round(death_base, 6),
            "batch_glycerol_charge_g_per_L": round(glycerol_charge, 2),
            "feed_start_h": round(feed_start, 3),
            "glycerol_stop_h": round(glycerol_stop, 3),
            "methanol_start_h": round(methanol_start, 3),
            "adaptation_tau_h": program["adaptation_tau_h"],
            "clone_modifiers": [clone_mu, clone_qp, clone_tolerance],
            "medium_modifiers": [glycerol_charge, medium_yield],
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={
            **result.balance,
            "clean_trajectory_carbon_audit": {k: round(v, 6) for k, v in audit.items()},
        },
        phases=default_phases(recipe, production_start_h=methanol_start, feed_start_h=feed_start),
        events=default_events(
            recipe,
            feed_start_h=feed_start,
            production_start_h=methanol_start,
            production_description="Methanol induction",
        ),
        series_groups=standard_groups(OFFLINE_METRICS, PROCESS_METRICS, ASSAY_METRICS),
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
            "production_start_h": round(methanol_start, 3),
            "induction_h": round(methanol_start, 3),
        },
        signatures=signatures,
        assay_plan={
            "Product Concentration (g/L)": {"from_h": recipe.induction_h},
            "Productivity (g/L/h)": {"from_h": recipe.induction_h},
            "Methanol (g/L)": {"from_h": recipe.induction_h},
        },
    )
