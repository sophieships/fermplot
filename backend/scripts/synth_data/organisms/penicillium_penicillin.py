"""Penicillium chrysogenum penicillin fed-batch on the mechanistic core.

The run is a two-phase secondary-metabolite process. A glucose batch gives fast filamentous
growth (Contois-style uptake capacity, doubling 6-10 h at 25 C) until the batch sugar crashes
near the feed start. A glucose-limited fed-batch then holds residual sugar in the milligram
per litre band where Bajpai-Reuss substrate-inhibited penicillin synthesis is active, so the
idiophase begins because the sugar ran out, not because the clock struck. Lactose in the
medium is catabolite-repressed while glucose is high and is consumed slowly through the
idiophase. Biomass plateaus when the carbon supply stops covering maintenance plus penicillin
synthesis, then turns down as starving hyphae vacuolate and autolyse. Penicillin hydrolyses
to penicilloic acid first-order with the IndPenSim pH/temperature rate law, so the titer
flattens in the last quarter of the batch. Broth viscosity rises with biomass and hyphal
length and feeds back on kLa as viscosity^-0.38, which is what makes DO control hard late.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.chemistry import COMPOUNDS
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
    q10_factor,
    ratkowsky_factor,
    reporting_grid_rows,
    resolve_planned,
    rq_series,
    run_reactor,
    scale_tier,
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
    "Dry Cell Weight (g/L)",
    "Product Concentration (g/L)",
    "Penicillin (g/L)",
]
PROCESS_METRICS = [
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
    "Sampled Volume (L)",
]
ASSAY_METRICS = [
    "Glucose (g/L)",
    "Lactose (g/L)",
    "Ammonia (mM)",
    "Broth Viscosity (cP)",
    "Productivity (g/L/h)",
    "Yield (%)",
]

DEFAULTS: dict[str, Any] = {
    # Setpoint 298 K (24.9 C) and pH 6.5 are the IndPenSim recipe values.
    # source: docs/synthetic-corpus-sources.md §6 (IndPenSim V2.02 source)
    "temperature_c": 25.0,
    "ph_setpoint": 6.5,
    # IndPenSim has no DO controller; a 30 % cascade setpoint is a modelling choice.
    # source: docs/synthetic-corpus-sources.md §6 (EJ row "A DO setpoint of 20-40 %")
    "do_setpoint_percent": 30.0,
    # Idiophase sugar feed per litre of broth; the ramp and taper multiply it.
    # engineering judgement (IndPenSim feeds volumetrically into a 58 kL vessel)
    "feed_rate_g_l_h": 1.30,
    "inoculum_density": 0.55,  # g DCW/L vegetative inoculum. engineering judgement
    "clone": "parent",
    "medium": "M1",
}
# Clone modifiers: (mu_max, qP, hyphal viscosity). Industrial penicillin strain lines differ
# in growth, specific productivity and morphology. engineering judgement
CLONES: dict[str, tuple[float, float, float]] = {
    "parent": (1.0, 1.0, 1.0),
    "A": (0.98, 1.16, 1.10),
    "B": (1.03, 1.08, 0.94),
    "C": (1.0, 1.03, 1.0),
    "D": (0.95, 0.86, 1.18),
    "E": (1.05, 0.96, 0.90),
    "F": (0.92, 0.78, 1.22),
}
# Medium modifiers: (batch glucose g/L, batch lactose g/L, qP factor). engineering judgement
MEDIA: dict[str, tuple[float, float, float]] = {
    "M1": (24.0, 35.0, 1.0),
    "M2": (21.0, 40.0, 1.06),
    "M3": (27.0, 30.0, 0.95),
}

SUGAR_FEED_G_PER_L = 600.0
# source: docs/synthetic-corpus-sources.md §6 (IndPenSim feed sugar 600 g/L)
SUGAR_FEED_DENSITY_KG_PER_L = 1.23
# Residual free ammonium is held at a setpoint by a nitrogen feed once the fed-batch starts;
# the medium charge is consumed through the batch phase. engineering judgement (IndPenSim
# controls nitrogen the same way, on a residual-nitrogen setpoint)
BATCH_AMMONIA_MM = 10.0
AMMONIA_SETPOINT_MM = 3.0
AMMONIA_FEED_GAIN_PER_H = 1.2
# The nitrogen feed is ratioed to the sugar feed and the pump has a ceiling, so a culture that
# tries to overgrow becomes nitrogen-limited before it thickens the broth past the oxygen
# transfer the vessel can supply. engineering judgement
AMMONIA_FEED_MAX_MMOL_PER_G_SUGAR = 0.45
# Biomass CH1.8O0.5N0.2 carries 0.2 mol N per 24.63 g C-mol -> 8.12 mmol N per g DCW.
BIOMASS_N_MMOL_PER_G = 0.2 / COMPOUNDS["biomass"].molar_mass_g_per_mol * 1000.0
# Penicillin G carries 2 N per 334.39 g.
PENICILLIN_N_MMOL_PER_G = 2.0 / COMPOUNDS["penicillin"].molar_mass_g_per_mol * 1000.0
# Only part of the nitrogen demand is met from the tracked free-ammonium pool; the rest is
# mineralised from the complex medium's organic nitrogen, which this model does not track.
# engineering judgement (the Ammonia column is a diagnostic pool, not a closed N balance)
AMMONIUM_SHARE_OF_N_DEMAND = 0.085
AMMONIA_G_PER_MMOL = COMPOUNDS["ammonia"].molar_mass_g_per_mol / 1000.0
# Penicilloic acid is penicillin plus one water.
PENICILLOIC_G_PER_PENICILLIN_G = (
    COMPOUNDS["penicilloic_acid"].molar_mass_g_per_mol
    / COMPOUNDS["penicillin"].molar_mass_g_per_mol
)
# Hydrolysis rate law k4 = exp(B1 + B2*pH + B3*T + B4*pH^2 + B5*T^2), T in K; 0.0026 1/h at
# pH 6.5 / 298 K. source: docs/synthetic-corpus-sources.md §6 (IndPenSim V2.02 source)
HYDROLYSIS_COEFFS = (-64.29, -1.825, 0.3649, 0.1280, -4.9496e-4)
# Apparent viscosity of a filamentous broth scales roughly as DCW^2-3; the reference point is
# the IndPenSim trace shape (low single digits at inoculation, peaking late) scaled to the
# 200-350 cP band this corpus's 250 L vessel is specified against. engineering judgement
VISCOSITY_BASE_CP = 2.0
VISCOSITY_COEFF = 0.630
VISCOSITY_EXPONENT = 2.0
# kLa = alpha * Vs^0.38 * (P/V)^0.34 * (eta/100)^-0.38: kLa scales as viscosity^-0.38.
# source: docs/synthetic-corpus-sources.md §6 (IndPenSim V2.02 source)
VISCOSITY_KLA_EXPONENT = -0.38
VISCOSITY_KLA_REFERENCE_CP = 50.0
VISCOSITY_KLA_FACTOR_MAX = 1.3
# Apparent viscosity at which crowding autolysis reaches its nominal rate. EJ
VISCOSITY_CROWDING_CP = 340.0
VISCOSITY_CROWDING_EXPONENT = 4.0
# Vacuolation rate at which half the synthetic capacity is gone: hollowed-out hyphae are
# lysing, not making penicillin, so the deviation costs titer twice. engineering judgement
VACUOLATION_QP_KI_PER_H = 0.030
BATCH_LAG_H = 2.5  # mycelial germination and adaptation. engineering judgement


def hydrolysis_rate_1_per_h(ph: float, temp_c: float) -> float:
    """Return the first-order penicillin hydrolysis constant at a pH and temperature."""
    b1, b2, b3, b4, b5 = HYDROLYSIS_COEFFS
    temp_k = temp_c + 273.15
    return math.exp(b1 + b2 * ph + b3 * temp_k + b4 * ph * ph + b5 * temp_k * temp_k)


def broth_viscosity_cp(biomass_g_per_l: float, hyphal_index: float) -> float:
    """Return apparent broth viscosity (cP) from biomass and hyphal elongation."""
    morphology = 0.55 + 0.45 * max(0.0, min(1.0, hyphal_index))
    return VISCOSITY_BASE_CP + VISCOSITY_COEFF * biomass_g_per_l**VISCOSITY_EXPONENT * morphology


@dataclass
class PenicilliumFamily:
    """Specific-rate model for a penicillin fed-batch (DCW in g/L)."""

    planned: dict[str, Any]
    mu_max_ref: float
    ks_glucose: float
    yxs: float
    ms: float
    qp_max: float
    q_lactose_max: float
    ks_lactose: float
    yps: float
    death_base_1_per_h: float
    death_starvation_1_per_h: float
    death_crowding_1_per_h: float
    death_vacuolation_1_per_h: float
    death_vacuolation_onset_h: float
    viscosity_factor: float
    feed_start_h: float
    induction_h: float
    duration_h: float
    product_compound: str = "penicillin"
    biomass_g_per_unit: float = 1.0
    biomass_amount_unit: str = "g"
    dead_species: str = "lysate"
    hidden_species: frozenset[str] = frozenset({"lysate", "penicilloic_acid"})
    species_compounds: dict[str, str] = field(default_factory=lambda: {"lysate": "biomass"})
    initial_carbon_g: float = 0.0
    hydrolysed_g_per_l: float = 0.0

    def temperature_factor(self, temp_c: float) -> float:
        """Return mu_max(T)/mu_max(25 C) on a Ratkowsky band.

        engineering judgement: no opened source gives a temperature series for
        P. chrysogenum; the band is chosen so growth peaks near 26-28 C.
        """
        return ratkowsky_factor(temp_c, t_min=4.0, t_max=38.0, c=0.25, t_ref=25.0)

    def qp_temperature_factor(self, temp_c: float) -> float:
        """Return qP(T)/qP(24 C): penicillin synthesis peaks below the growth optimum.

        engineering judgement (no opened source gives a qP temperature series)
        """
        return math.exp(-0.5 * ((temp_c - 24.0) / 4.0) ** 2)

    def ph_factor(self, ph: float) -> float:
        """Return the growth and uptake factor for broth pH.

        engineering judgement, centred on the IndPenSim pH setpoint of 6.5.
        """
        return math.exp(-0.5 * ((ph - 6.5) / 0.8) ** 2)

    def sugar_feed_g_per_l_h(self, time_h: float, ctx: Context) -> float:
        """Return the planned sugar feed per litre of broth at a time.

        A ramp from 0.4x to 1.6x of the planned rate through the trophophase, a step down to
        1.15x at the idiophase transition, then a taper to 0.85x. The shape follows IndPenSim's
        staged sugar schedule (8 -> 150 L/h peak over ~24 h, cut back, then a long taper).
        source: docs/synthetic-corpus-sources.md §6 (IndPenSim sugar feed schedule)
        """
        planned = ctx.planned["feed_rate_g_l_h"]
        if time_h < self.feed_start_h:
            return 0.0
        if time_h < self.induction_h:
            ramp = (time_h - self.feed_start_h) / max(self.induction_h - self.feed_start_h, 1e-6)
            return planned * (0.40 + 1.20 * ramp)
        taper = (time_h - self.induction_h) / max(self.duration_h - self.induction_h, 1e-6)
        return planned * (1.15 - 0.30 * min(taper, 1.0))

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates for the current state."""
        glucose = state.species.get("glucose", 0.0)
        lactose = state.species.get("lactose", 0.0)
        ammonia = state.custom.get("ammonia_mm", 0.0)
        hyphal = state.custom.get("hyphal_index", 0.0)
        viscosity = broth_viscosity_cp(state.x, hyphal) * self.viscosity_factor
        temp_f = self.temperature_factor(state.temp_c)
        ph_f = self.ph_factor(state.ph)
        # Growth is inhibited below ~10 % of saturation and penicillin synthesis below ~30 %
        # of IndPenSim's own DO scale, whose zero-time DO is supersaturated (15 mg/L); mapped
        # onto percent of air saturation the synthesis threshold lands near 15 %, so both
        # terms are flat across the 20-45 % operating band and only bite in a real crash.
        # source: docs/synthetic-corpus-sources.md §6 (thresholds); the mapping is EJ.
        do = max(state.do_percent, 0.0)
        o2_growth = do / (do + 3.0)
        o2_product = do * do / (do * do + 8.0**2)
        nitrogen_f = ammonia / (0.25 + ammonia)
        # Maintenance respiration follows a Q10 of 2, so a warm batch burns more of the feed
        # before any of it becomes biomass. engineering judgement
        ms = self.ms * q10_factor(state.temp_c, t_ref=25.0, q10=2.0)
        # Penicillin: Bajpai-Reuss substrate inhibition; synthesis peaks near 3 mg/L residual
        # sugar and is suppressed by the batch sugar concentration.
        # source: docs/synthetic-corpus-sources.md §6 (catabolite repression optimum ~2 mg/L)
        vacuolation = self.death_vacuolation_1_per_h / (
            1.0 + math.exp(-(state.time_h - self.death_vacuolation_onset_h) / 6.0)
        )
        qp_capacity = self.qp_max * glucose / (1.0e-4 + glucose + glucose * glucose / 0.1)
        qp_capacity *= self.qp_temperature_factor(state.temp_c) * ph_f * o2_product * nitrogen_f
        qp_capacity *= ctx.lag_factor / (1.0 + vacuolation / VACUOLATION_QP_KI_PER_H)
        mu_ceiling = self.mu_max_ref * temp_f * ph_f * ctx.lag_factor * o2_growth * nitrogen_f
        # Sugar demand at full speed: growth, maintenance and the product's carbon draw. The
        # requested uptake is exactly the Monod rate of that demand, which is what keeps the
        # residual settling smoothly instead of chattering at the 0.2 h step of this program.
        qs_demand = mu_ceiling / self.yxs + ms + qp_capacity / self.yps
        q_glucose = monod(glucose, qs_demand, self.ks_glucose)
        # Lactose is catabolite-repressed while glucose is high (Kr 0.02 g/L) and is the slow
        # carbon source of the idiophase; it only makes up the sugar the feed does not supply.
        # engineering judgement
        repression = 1.0 / (1.0 + glucose / 0.02)
        q_lactose = monod(lactose, self.q_lactose_max, self.ks_lactose)
        q_lactose *= repression * temp_f * ph_f * ctx.lag_factor * o2_growth
        q_lactose = min(q_lactose, max(qs_demand - q_glucose, 0.0))
        # Maintenance is paid first, then penicillin synthesis, then growth.
        qs_available = q_glucose + q_lactose
        after_maintenance = max(qs_available - ms, 0.0)
        qp = qp_capacity
        if qp_capacity / self.yps > after_maintenance:
            qp = after_maintenance * self.yps
        glucose_for_product = qp / self.yps
        mu = min(max(after_maintenance - glucose_for_product, 0.0) * self.yxs, mu_ceiling)
        # Autolysis: a base vacuolation rate plus starvation once the carbon supply stops
        # covering maintenance for the standing biomass. engineering judgement, shaped to the
        # IndPenSim reference batch (plateau ~144 h then a net -0.001 to -0.002 1/h decline)
        starvation = max(0.0, ms - qs_available) / ms
        death = self.death_base_1_per_h + self.death_starvation_1_per_h * starvation
        death += 0.004 * max(0.0, 1.0 - do / 4.0)
        # Crowding: once the broth thickens, oxygen no longer reaches the inside of the
        # mycelial clumps and those cores autolyse, which is what stops a filamentous
        # fed-batch from thickening without limit. engineering judgement shaped by
        # docs/synthetic-corpus-sources.md §6 (Meyer 2021: pellets carry anoxic cores).
        death += (
            self.death_crowding_1_per_h
            * (viscosity / VISCOSITY_CROWDING_CP) ** VISCOSITY_CROWDING_EXPONENT
        )
        # A vacuolation deviation (zero on a healthy run) switches on mid-batch and hollows
        # out the hyphae, so the trophophase looks normal and the idiophase loses both its
        # productive biomass and that biomass's synthetic capacity.
        death += vacuolation
        k_hydrolysis = hydrolysis_rate_1_per_h(state.ph, state.temp_c)
        hydrolysed = k_hydrolysis * state.p
        consumption = {
            "glucose": q_glucose * state.x,
            "lactose": q_lactose * state.x,
        }
        production = {
            "product": qp * state.x - hydrolysed,
            "penicilloic_acid": PENICILLOIC_G_PER_PENICILLIN_G * hydrolysed,
        }
        # Protons: ammonium assimilation plus the carboxyl released by penicillin and by its
        # hydrolysis to penicilloic acid.
        proton = BIOMASS_N_MMOL_PER_G * AMMONIUM_SHARE_OF_N_DEMAND * mu * state.x
        penicillin_mm = 1000.0 / COMPOUNDS["penicillin"].molar_mass_g_per_mol
        proton += (qp * state.x + hydrolysed) * penicillin_mm
        feed_g_l_h = self.sugar_feed_g_per_l_h(state.time_h, ctx)
        feed_g_l_h *= ctx.calibration["feed_pump_factor"]
        dilution_1_per_h = feed_g_l_h / SUGAR_FEED_G_PER_L
        nitrogen_feed = 0.0
        if state.time_h >= self.feed_start_h:
            nitrogen_feed = AMMONIA_FEED_GAIN_PER_H * max(0.0, AMMONIA_SETPOINT_MM - ammonia)
            nitrogen_feed = min(nitrogen_feed, AMMONIA_FEED_MAX_MMOL_PER_G_SUGAR * feed_g_l_h)
        biomass_n = AMMONIUM_SHARE_OF_N_DEMAND * BIOMASS_N_MMOL_PER_G * mu * state.x
        penicillin_n = AMMONIUM_SHARE_OF_N_DEMAND * PENICILLIN_N_MMOL_PER_G * qp * state.x
        ammonia_rate = nitrogen_feed
        ammonia_rate -= biomass_n
        ammonia_rate -= penicillin_n
        ammonia_rate -= ammonia * dilution_1_per_h
        # Hyphal elongation index: builds while the culture grows, fragments under shear.
        hyphal_rate = 0.9 * mu * (1.0 - hyphal) - 0.0035 * hyphal
        kla_factor = min(
            VISCOSITY_KLA_FACTOR_MAX,
            (max(viscosity, 1.0) / VISCOSITY_KLA_REFERENCE_CP) ** VISCOSITY_KLA_EXPONENT,
        )
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            degradation={"product": hydrolysed},
            proton_mmol_per_l_h=proton,
            custom={
                "ammonia_mm": ammonia_rate,
                "hyphal_index": hyphal_rate,
                "hydrolysed_g_per_l": hydrolysed,
                "ammonia_delivered_g": nitrogen_feed * state.v * AMMONIA_G_PER_MMOL,
                "ammonia_consumed_g": (biomass_n + penicillin_n) * state.v * AMMONIA_G_PER_MMOL,
            },
            kla_factor=kla_factor,
        )

    def ledger_pools(self, state: State) -> dict[str, float]:
        """Return the free-ammonium pool in g/L, integrated as a concentration."""
        return {"ammonia": max(state.custom.get("ammonia_mm", 0.0), 0.0) * AMMONIA_G_PER_MMOL}

    def ledger_flows(self, state: State) -> dict[str, dict[str, float]]:
        """Return the ammonia the nitrogen feed delivered and growth assimilated, in grams."""
        return {
            "ammonia": {
                "delivered": state.custom.get("ammonia_delivered_g", 0.0),
                "consumed": state.custom.get("ammonia_consumed_g", 0.0),
            }
        }

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """Return the sugar feed rate (L/h) from the staged schedule."""
        rate = self.sugar_feed_g_per_l_h(state.time_h, ctx)
        if rate <= 0.0:
            return {}
        return {"sugar_feed": rate * state.v / SUGAR_FEED_G_PER_L}

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """No bolus additions."""
        return {}

    def temperature_setpoint(self, time_h: float, ctx: Context) -> float:
        """Return the single fermentation setpoint (no temperature shift in this process)."""
        return ctx.planned["temperature_c"]

    def columns(self, state: State, rates: Rates, ctx: Context) -> dict[str, float]:
        """Return the Penicillium specific columns."""
        time_h = state.time_h
        hyphal = state.custom.get("hyphal_index", 0.0)
        viscosity = broth_viscosity_cp(state.x, hyphal) * self.viscosity_factor
        consumed_g = (
            self.initial_carbon_g
            + state.delivered_kg.get("glucose", 0.0) * 1000.0
            - (state.species.get("glucose", 0.0) + state.species.get("lactose", 0.0)) * state.v
        )
        return {
            "Dry Cell Weight (g/L)": state.x,
            "Product Concentration (g/L)": state.p,
            "Penicillin (g/L)": state.p,
            "Glucose Delivered (kg)": state.delivered_kg.get("glucose", 0.0),
            "Glucose (g/L)": state.species.get("glucose", 0.0),
            "Lactose (g/L)": state.species.get("lactose", 0.0),
            "Ammonia (mM)": max(state.custom.get("ammonia_mm", 0.0), 0.0),
            "Broth Viscosity (cP)": viscosity,
            "Productivity (g/L/h)": state.p / time_h if time_h > 0 else 0.0,
            "Yield (%)": 100.0 * state.p * state.v / max(consumed_g, 1e-9),
        }


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate a coherent Penicillium chrysogenum penicillin fed-batch."""
    rng = np.random.default_rng(recipe.seed)
    planned = resolve_planned(recipe, DEFAULTS)
    anomaly = recipe.anomaly_profile
    # process_development widens every drawn parameter and moves the feed start late.
    spread = 2.0 if anomaly == "process_development" else 1.0
    clone_mu, clone_qp, clone_visc = CLONES.get(
        planned["clone"],
        (
            label_modifier(planned["clone"], "pen-mu", 0.06),
            label_modifier(planned["clone"], "pen-qp", 0.20),
            label_modifier(planned["clone"], "pen-visc", 0.15),
        ),
    )
    glucose_0, lactose_0, medium_qp = MEDIA.get(
        planned["medium"],
        (24.0, 35.0, label_modifier(planned["medium"], "pen-qp", 0.08)),
    )
    # mu_max 0.086-0.112 1/h for P. chrysogenum DS17690 (doubling 6.2-8.1 h).
    # source: docs/synthetic-corpus-sources.md §6 (Douma et al. 2011, BMC Syst Biol 5:132)
    mu_max = 0.095 * clone_mu * float(rng.normal(1.0, 0.030 * spread))
    # Yxs 0.45 g/g on sugar; ms 0.025 g/g/h sets where biomass plateaus. engineering judgement
    yxs = 0.45 * float(rng.normal(1.0, 0.018 * spread))
    ms = 0.025 * float(rng.normal(1.0, 0.022 * spread))
    # qP 0.013 g/g/h early decaying to 0.004-0.006; the Haldane term realises ~0.94 of qp_max.
    # source: docs/synthetic-corpus-sources.md §6 (derived from the IndPenSim reference batch)
    qp_max = 0.0137 * clone_qp * medium_qp * float(rng.normal(1.0, 0.085 * spread))
    q_lactose_max = 0.0090 * float(rng.normal(1.0, 0.05 * spread))
    death_base = 0.00085 * float(rng.normal(1.0, 0.08 * spread))
    death_starvation = 0.010
    death_crowding = 0.0038
    death_vacuolation = 0.0
    if anomaly == "underperforming":
        # Physical cause: a hyphal vacuolation deviation autolyses the culture from mid-batch,
        # so the productive biomass of the idiophase is far lower. Titer is never scaled.
        death_vacuolation = float(rng.uniform(0.0100, 0.0135))
        death_starvation *= 1.6
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.6 * spread))
    if anomaly == "process_development":
        feed_start += 6.0  # deliberate late feed start
    induction = max(recipe.induction_h + float(rng.normal(0.0, 0.8 * spread)), feed_start + 1.0)
    family = PenicilliumFamily(
        planned=planned,
        mu_max_ref=mu_max,
        # Ks 0.03 g/L puts the glucose-limited residual in the milligram per litre band where
        # the Bajpai-Reuss synthesis optimum sits. engineering judgement
        ks_glucose=0.03,
        yxs=yxs,
        ms=ms,
        qp_max=qp_max,
        q_lactose_max=q_lactose_max,
        ks_lactose=2.0,
        # 3.3 g sugar per g penicillin: the product carries 0.575 g C/g against sugar's
        # 0.400 g C/g, and this model has no phenylacetic-acid precursor pool, so the whole
        # side chain's carbon is drawn from sugar too. engineering judgement
        yps=0.30,
        death_base_1_per_h=death_base,
        death_starvation_1_per_h=death_starvation,
        death_crowding_1_per_h=death_crowding,
        death_vacuolation_1_per_h=death_vacuolation,
        death_vacuolation_onset_h=0.62 * induction,
        viscosity_factor=clone_visc,
        feed_start_h=feed_start,
        induction_h=induction,
        duration_h=recipe.duration_h,
    )
    # A filamentous broth is never run at the microbial turndown: the impellers sit at ~45 %
    # of maximum from inoculation and the sparger at 0.6 vvm, so there is transfer headroom
    # before the viscosity penalty bites. engineering judgement
    tier = scale_tier(recipe.scale_l)
    config = microbial_reactor_config(
        recipe.scale_l,
        planned,
        # Charge 0.56 of nominal and finish near 0.86, the IndPenSim reference batch's fill.
        # source: docs/synthetic-corpus-sources.md §6 (V0 58 kL, peak 85.7 kL of 100 kL)
        initial_volume_l=0.56 * recipe.scale_l,
        agitation_min_rpm=round(0.45 * tier["agitation"][1]),
        airflow_min_vvm=0.6,
        airflow_max_vvm=1.6,
        # 4 M potassium hydroxide, so the base does not double as a nitrogen source.
        base_molarity=4.0,
        base_density_kg_per_l=1.19,
        buffer_capacity_mmol_per_l_ph=30.0,
        temperature_ramp_c_per_h=6.0,
        temperature_tau_h=0.5,
        # A 250 L fungal cascade fighting a thickening broth is detuned: a slow integral and
        # a well-damped probe, or the loop limit-cycles against the viscosity feedback.
        do_ki_per_h=0.02,
        do_output_rate_per_h=0.8,
        do_deadband_percent=2.0,
        do_probe_tau_h=0.6,
    )
    family.initial_carbon_g = (glucose_0 + lactose_0) * config.initial_volume_l
    result = run_reactor(
        recipe,
        family,
        config,
        {
            "sugar_feed": FeedSolution(
                "sugar_feed", {"glucose": SUGAR_FEED_G_PER_L}, SUGAR_FEED_DENSITY_KG_PER_L
            )
        },
        planned=planned,
        rng=rng,
        initial_species={
            "glucose": glucose_0,
            "lactose": lactose_0,
            "lysate": 0.0,
            "penicilloic_acid": 0.0,
        },
        initial_biomass=planned["inoculum_density"],
        initial_custom={
            "ammonia_mm": BATCH_AMMONIA_MM,
            "hyphal_index": 0.0,
            "hydrolysed_g_per_l": 0.0,
        },
        lag_h=BATCH_LAG_H,
        sampling_profile="long_batch",
        batch_end_h=feed_start,
        event_times_h=(feed_start, induction),
    )
    rows = result.rows
    final = rows[-1]
    audit = clean_trajectory_carbon_audit(
        rows,
        substrate_columns={"Glucose (g/L)": "glucose", "Lactose (g/L)": "lactose"},
        delivered_columns={"Glucose Delivered (kg)": "glucose"},
        biomass_column="Dry Cell Weight (g/L)",
        biomass_g_per_unit=1.0,
        product_column="Penicillin (g/L)",
        product_compound="penicillin",
    )
    depletion = next(
        (r["Time (h)"] for r in rows if r["Glucose (g/L)"] < 0.5 and r["Time (h)"] > 2.0),
        recipe.duration_h,
    )
    onset = next((r["Time (h)"] for r in rows if r["Penicillin (g/L)"] >= 0.1), recipe.duration_h)
    # Exponential growth runs from the end of the lag to the batch sugar crash; the fit is
    # taken on hourly points so it uses the same resolution an operator's samples would.
    fit_end = min(depletion, max(feed_start, 0.25 * recipe.duration_h))
    growth_rows = [
        r
        for r in reporting_grid_rows(reporting_grid_rows(rows, recipe.dt_h), 1.0)
        if BATCH_LAG_H <= r["Time (h)"] <= fit_end
    ]
    fit = fit_exponential_phase(
        [r["Time (h)"] for r in growth_rows],
        [r["Dry Cell Weight (g/L)"] for r in growth_rows],
        min_points=6,
    )
    rq = rq_series(rows)
    batch_rq = [v for t, v in rq if 4.0 <= t < min(depletion, feed_start)]
    feed_rq = [v for t, v in rq if feed_start <= t < induction]
    production_rq = [v for t, v in rq if t >= induction]
    peak_penicillin = max(r["Penicillin (g/L)"] for r in rows)
    max_dcw = max(r["Dry Cell Weight (g/L)"] for r in rows)
    max_viscosity = max(r["Broth Viscosity (cP)"] for r in rows)
    hydrolysis_loss = result.state.custom.get("hydrolysed_g_per_l", 0.0)
    late_start = min(induction, recipe.duration_h)
    late_do = [r["DO (%)"] for r in rows if r["Time (h)"] >= late_start]
    feed_rows = [r for r in rows if r["Time (h)"] >= feed_start]
    if len(feed_rows) > 1:
        delivered = feed_rows[-1]["Glucose Delivered (kg)"] - feed_rows[0]["Glucose Delivered (kg)"]
        mean_feed_g_l_h = (
            delivered
            * 1000.0
            / (feed_rows[-1]["Time (h)"] - feed_rows[0]["Time (h)"])
            / max(window_mean(feed_rows, "Vessel Volume (L)", feed_start, recipe.duration_h), 1e-9)
        )
    else:
        mean_feed_g_l_h = 0.0
    recorded = {
        **result.recorded,
        "feed_rate_g_l_h": round(mean_feed_g_l_h, 4),
        "inoculum_density": round(rows[0]["Dry Cell Weight (g/L)"], 4),
        "clone": planned["clone"],
        "medium": planned["medium"],
    }
    signatures = {
        "mu_max_fit_1_per_h": round(fit["mu_1_per_h"], 4),
        "doubling_time_h": round(fit["doubling_time_h"], 3),
        "exponential_phase_r2": round(fit["r2"], 5),
        "exponential_window_h": [round(fit["start_h"], 2), round(fit["end_h"], 2)],
        "lag_h": round(BATCH_LAG_H * result.calibration["lag_factor"], 3),
        "glucose_depletion_h": round(depletion, 2),
        "penicillin_onset_h": round(onset, 2),
        "peak_penicillin_g_per_L": round(peak_penicillin, 3),
        "penicillin_at_harvest_g_per_L": round(final["Penicillin (g/L)"], 3),
        "hydrolysis_loss_g_per_L": round(hydrolysis_loss, 3),
        "max_viscosity_cP": round(max_viscosity, 2),
        "min_do_percent_late": round(min(late_do), 2) if late_do else None,
        "lactose_final_g_per_L": round(final["Lactose (g/L)"], 3),
        "max_dcw_g_per_L": round(max_dcw, 3),
        "dcw_at_harvest_g_per_L": round(final["Dry Cell Weight (g/L)"], 3),
        "rq_mean_batch": round(float(np.mean(batch_rq)), 3) if batch_rq else None,
        "rq_mean_feed_phase": round(float(np.mean(feed_rq)), 3) if feed_rq else None,
        "rq_mean_production": round(float(np.mean(production_rq)), 3) if production_rq else None,
        "peak_our_mmol_per_l_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 2),
        "min_do_percent": round(min(r["DO (%)"] for r in rows if r["Time (h)"] > 2.0), 2),
        "max_co2_offgas_percent": round(max(r["CO2 (%)"] for r in rows), 3),
        "sample_count": len(result.sample_times_h),
    }
    truth_metrics = {
        "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
        "max_dcw_g_per_L": round(max_dcw, 3),
        "max_viscosity_cP": round(max_viscosity, 3),
        "penicillin_at_harvest_g_per_L": round(final["Penicillin (g/L)"], 3),
        "max_penicillin_g_per_L": round(peak_penicillin, 3),
        "hydrolysis_loss_g_per_L": round(hydrolysis_loss, 3),
        "final_lactose_g_per_L": round(final["Lactose (g/L)"], 3),
        "productivity_g_per_L_per_h": round(final["Productivity (g/L/h)"], 4),
        "peak_OUR_mmol_per_L_per_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 3),
        **biomass_yields(result.balance["species_ledger"], ("glucose", "lactose")),
    }
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "mu_max_1_per_h": round(mu_max, 4),
            "Ks_glucose_g_per_L": family.ks_glucose,
            "Yxs_g_per_g": round(yxs, 4),
            "ms_g_per_g_per_h": round(ms, 4),
            "qp_max_g_per_g_per_h": round(qp_max, 5),
            "Yps_g_per_g": family.yps,
            "q_lactose_max_g_per_g_per_h": round(q_lactose_max, 5),
            "death_base_1_per_h": round(death_base, 5),
            "death_starvation_1_per_h": round(death_starvation, 5),
            "death_crowding_1_per_h": round(death_crowding, 5),
            "death_vacuolation_1_per_h": round(death_vacuolation, 5),
            "hydrolysis_k_1_per_h": round(
                hydrolysis_rate_1_per_h(planned["ph_setpoint"], planned["temperature_c"]), 5
            ),
            "feed_start_h": round(feed_start, 3),
            "induction_h": round(induction, 3),
            "initial_glucose_g_per_L": glucose_0,
            "initial_lactose_g_per_L": lactose_0,
            "clone_modifiers": [clone_mu, clone_qp, clone_visc],
            "medium_modifiers": [glucose_0, lactose_0, medium_qp],
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={
            **result.balance,
            "clean_trajectory_carbon_audit": {k: round(v, 6) for k, v in audit.items()},
        },
        phases=default_phases(recipe, production_start_h=induction, feed_start_h=feed_start),
        events=default_events(
            recipe,
            feed_start_h=feed_start,
            production_start_h=induction,
            production_event_type="production_start",
            production_description="Idiophase feed-program transition",
        ),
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
            "production_start_h": round(induction, 3),
        },
        signatures=signatures,
        assay_plan={
            "Product Concentration (g/L)": {"from_h": recipe.feed_start_h},
            "Penicillin (g/L)": {"from_h": recipe.feed_start_h},
            "Productivity (g/L/h)": {"from_h": recipe.feed_start_h},
            "Yield (%)": {"from_h": recipe.feed_start_h},
        },
    )
