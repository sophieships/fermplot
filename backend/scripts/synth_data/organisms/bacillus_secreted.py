"""Bacillus secreted-enzyme fed-batch on the mechanistic core.

Glucose batch growth at a Ratkowsky-banded mu_max with acetate overflow above a critical
uptake rate, then a glucose-limited exponential feed capped at the planned feed rate and
throttled by residual glucose. A mineral nitrogen pool is drawn down by growth; when it runs
out the culture stops growing and switches to secretion, which is the production trigger the
recipe designer sets through ``induction_h``. Product and the host protease are both secreted
proteins formed mostly non-growth-associated (Luedeking-Piret with a dominant beta term);
the protease degrades the product first-order, so titer peaks and then declines in long runs,
and the pH setpoint trades protease yield against product retention.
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
    State,
    biomass_yields,
    clean_trajectory_carbon_audit,
    fit_exponential_phase,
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
    bounded,
    default_events,
    default_phases,
    round_rows,
    standard_groups,
)

OFFLINE_METRICS = ["OD 600", "Dry Cell Weight (g/L)", "Product Concentration (g/L)"]
PROCESS_METRICS = [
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
    "Sampled Volume (L)",
]
ASSAY_METRICS = [
    "Glucose (g/L)",
    "Total Nitrogen (g/L)",
    "Acetate (g/L)",
    "Protease Activity (AU/mL)",
    "Foam Proxy",
    "Productivity (g/L/h)",
    "Yield (%)",
]

DEFAULTS: dict[str, Any] = {
    # 37 C for high-cell-density B. subtilis; B. licheniformis protease is run 30-36 C.
    # source: docs/synthetic-corpus-sources.md §5 (Kittler 2025; Klausmann 2021)
    "temperature_c": 37.0,
    # pH 7.0 is the setpoint used in every cited Bacillus fed-batch; the 6.8-7.2 band is a
    # convention. source: docs/synthetic-corpus-sources.md §5 (Klausmann 2021; Hiller 2024)
    "ph_setpoint": 7.0,
    # DO practice spans 25-50 %; 30 % is the Kittler-style setpoint.
    # source: docs/synthetic-corpus-sources.md §5 (Kittler 2025)
    "do_setpoint_percent": 30.0,
    # Maximum glucose feed rate per litre of broth during the feed phase; the pump is
    # throttled below this whenever residual glucose rises. engineering judgement
    "feed_rate_g_l_h": 5.0,
    "inoculum_density": 0.03,
    "clone": "parent",
    "medium": "M1",
}

# Clone modifiers: (qP, protease secretion). The parent is the wild-type production strain;
# low-protease clones are the WB600-style hosts. engineering judgement, mechanism from
# docs/synthetic-corpus-sources.md §5 (Wu 1991: WB600 keeps 0.32 % of wild-type protease)
CLONES: dict[str, tuple[float, float]] = {
    "parent": (1.00, 1.00),
    "A": (1.25, 0.88),
    "B": (1.15, 1.05),
    "C": (1.05, 0.98),
    "D": (0.85, 1.18),
    "E": (0.95, 0.92),
    "F": (0.75, 1.30),
}
# Medium modifiers: (batch glucose g/L, batch nitrogen g N/L, qP factor, protease factor).
# M1 is the current process. Richer nitrogen buys biomass but costs specific product: the
# C:N optimum for product sits above the one for biomass.
# source: docs/synthetic-corpus-sources.md §5 (Kwon 2011: max biomass at 0.2 g glucose per g
# peptone, max product at 0.33 g/g); the individual factors are engineering judgement.
MEDIA: dict[str, tuple[float, float, float, float]] = {
    "M1": (30.0, 3.00, 1.00, 1.00),
    "M2": (30.0, 3.50, 1.05, 0.94),
    "M3": (30.0, 2.60, 0.90, 0.95),
}

# mu_max 0.67 1/h (doubling 1.03 h) for B. subtilis 168 on glucose batch.
# source: docs/synthetic-corpus-sources.md §5 (Tannler, Decasper & Sauer 2008)
MU_MAX_REF_1_PER_H = 0.67
# Oxidative biomass yield and maintenance; the apparent batch yield is lower because of
# overflow. engineering judgement (consistent with Hiller 2024 mu-controlled fed-batch)
YXS_G_PER_G = 0.45
MAINTENANCE_G_PER_G_H = 0.040
KS_GLUCOSE_G_PER_L = 0.08  # engineering judgement
# Secretion draws about 0.03 g glucose/g/h against an uptake capacity near 2 g/g/h, so it
# half-saturates where the transporter delivers that small share: 0.08 * 0.03 / 2 is about
# 0.001 g/L, rounded up. Glucose-limited feeding (residual 0.01-0.02 g/L) therefore keeps
# secretion near full rate. engineering judgement
KS_GLUCOSE_SECRETION_G_PER_L = 0.002
KS_ACETATE_G_PER_L = 0.30  # engineering judgement
# Overflow starts once glucose uptake exceeds the mu ~0.28 1/h respiratory ceiling, and the
# batch culture on excess glucose runs well above it.
# source: docs/synthetic-corpus-sources.md §5 (Hiller 2024: no acetate at mu <= 0.25 1/h,
# 2.6-3 g/L at mu 0.3-0.4 1/h; max metabolisable feed between mu 0.25 and 0.3 1/h)
MU_OVERFLOW_THRESHOLD_1_PER_H = 0.28
QS_MAX_G_PER_G_H = 1.96  # engineering judgement: reaches mu_max with the overflow split
YIELD_OVERFLOW_G_PER_G = 0.30  # biomass yield on overflow carbon. engineering judgement
ACETATE_YIELD_G_PER_G = 0.18  # acetate share of overflow carbon. engineering judgement
# Overflow also runs to acetoin (and 2,3-butanediol, lumped in with it). Acetoin is more
# reduced than glucose per C-mol (5.0 against 4.0), so excreting it raises RQ above the ~1.05
# that acetate alone can reach; the yield is set so batch RQ lands just above 1.1.
# source: docs/synthetic-corpus-sources.md §5 ("acetate and acetoin spike while glucose is
# still in excess"); the yield itself is engineering judgement.
ACETOIN_YIELD_G_PER_G = 0.100
# B. subtilis has no glyoxylate shunt, so acetate re-uptake is slow and never complete, but
# acetoin is drawn back down under carbon limitation.
# source: docs/synthetic-corpus-sources.md §5 (Kabisch 2013; trajectory signature paragraph)
Q_ACETATE_MAX_G_PER_G_H = 0.011
Q_ACETOIN_MAX_G_PER_G_H = 0.020  # engineering judgement
KS_ACETOIN_G_PER_L = 0.40  # engineering judgement

# Elemental nitrogen content from the core's formulas: biomass CH1.8O0.5N0.2 (24.63 g per
# C-mol) and secreted protein CH1.58O0.31N0.27 (22.34 g per C-mol).
N_PER_G_BIOMASS = 0.2 * 14.007 / 24.63
N_PER_G_PROTEIN = 0.27 * 14.007 / 22.34
KS_NITROGEN_G_PER_L = 0.08  # growth saturation on assimilable N. engineering judgement
KS_NITROGEN_PRODUCTION_G_PER_L = 0.35  # secretion switch. engineering judgement
KS_NITROGEN_TURNOVER_G_PER_L = 0.25  # protein turnover supplies product N. engineering judgement
NITROGEN_LIMIT_G_PER_L = 0.25  # reporting threshold for the limitation signature

# Secreted product: Luedeking-Piret with a dominant non-growth-associated term gated by the
# nitrogen-limitation switch, and a secretion capacity that decays with time under limitation
# (the sporulation-onset decline). engineering judgement; titer band anchored on
# docs/synthetic-corpus-sources.md §5 (Manabe 2013: ~5.5 g/L best-case secreted enzyme)
ALPHA_G_PER_G = 0.020
BETA_G_PER_G_H = 0.0115
TAU_SECRETION_H = 34.0
YPS_G_PER_G = 0.45  # product carbon drawn from glucose. engineering judgement
# Host protease: AprE/NprE secretion under the same switch plus AprX released on lysis.
# source: docs/synthetic-corpus-sources.md §5 (Harwood & Kikuchi 2022; Kodama 2007)
BETA_PROTEASE_G_PER_G_H = 1.35e-4
TAU_PROTEASE_H = 90.0
LYSIS_PROTEASE_G_PER_G = 0.010  # engineering judgement
AU_PER_ML_PER_G_PER_L = 15.0  # assay calibration. engineering judgement
# First-order product loss per AU/mL of protease; sized for 10-30 % of peak titer over the
# last 10-20 h in a wild-type host.
# source: docs/synthetic-corpus-sources.md §5 (loss magnitude is an EJ row there)
K_DEGRADATION_PER_AU_H = 0.0055
BASAL_LYSIS_1_PER_H = 0.0016  # late-stationary lysis. engineering judgement

OD_PER_G_DCW = 1.0 / 0.42  # engineering judgement
GLUCOSE_FEED_G_PER_L = 500.0  # 50 % w/w glucose feed
# source: docs/synthetic-corpus-sources.md §5 (Hiller 2024; Klausmann 2021)
GLUCOSE_FEED_DENSITY_KG_PER_L = 1.23
MU_SET_FEED_1_PER_H = 0.13  # exponential feed setpoint. source: §5 (Hiller 2024: 0.1 typical)
GLUCOSE_CONTROL_G_PER_L = 1.5  # feed throttle band. engineering judgement
FEED_RAMP_H = 2.0  # pump soft start; ramping the feed in over ~2 h keeps a starved
# culture from outrunning the DO cascade at the feed restart. engineering judgement
# The glucose feed carries a nitrogen supplement (yeast extract / ammonium) well below the
# C:N ratio of biomass, so the feed phase stays nitrogen limited while secretion still has
# nitrogen to work with. engineering judgement
NITROGEN_FEED_G_PER_L = 4.0
BATCH_LAG_H = 2.0  # engineering judgement
# Sodium hydroxide, not ammonia: an NH3-pH auxostat would feed back exactly the nitrogen the
# culture assimilates and nitrogen limitation would never arrive.
# source: docs/synthetic-corpus-sources.md §5 (Manabe 2013 uses an NH3-pH auxostat)
BASE_MOLARITY = 4.0
BASE_DENSITY_KG_PER_L = 1.14
PROTON_MMOL_PER_G_BIOMASS = 8.6  # ammonium assimilation. engineering judgement
ACETATE_MOLAR_MASS_G_PER_MMOL = 0.060052


def _ph_growth_factor(ph: float) -> float:
    """Return mu(pH)/mu(7.05): a broad optimum just above neutral. engineering judgement."""
    return math.exp(-(((ph - 7.05) / 0.80) ** 2))


def _ph_secretion_factor(ph: float) -> float:
    """Return the protease secretion factor: alkaline proteases are made better at 7.2."""
    # source: docs/synthetic-corpus-sources.md §5 (pH 6.5/7.0/7.2 all used in practice)
    return bounded(1.0 + 0.72 * (ph - 7.0), 0.4, 1.6)


def _ph_activity_factor(ph: float) -> float:
    """Return the in-broth proteolytic activity factor (alkaline optimum)."""
    # engineering judgement; the 6.8-vs-7.2 retention trade-off is the designed effect
    return bounded(1.0 + 1.5 * (ph - 7.0), 0.3, 2.0)


@dataclass
class BacillusFamily:
    """Specific-rate model for a Bacillus secreted-enzyme fed-batch."""

    planned: dict[str, Any]
    mu_max_ref: float
    yxs: float
    ms: float
    alpha: float
    beta: float
    beta_protease: float
    lysis_release: float
    degradation_rate: float
    feed_start_h: float
    initial_nitrogen_g: float = 0.0
    sampled_nitrogen_g: float = 0.0
    x_at_feed_start: float | None = None
    v_at_feed_start: float | None = None
    initial_glucose_g: float = 0.0
    initial_biomass_g: float = 0.0
    _last_sampled_l: float = 0.0
    product_compound: str = "protein"
    biomass_g_per_unit: float = 1.0
    biomass_amount_unit: str = "g"
    dead_species: str = "lysate"
    hidden_species: frozenset[str] = frozenset({"lysate", "protease", "peptides", "acetoin"})
    species_compounds: dict[str, str] = field(
        default_factory=lambda: {
            "lysate": "biomass",
            "protease": "protein",
            "peptides": "protein",
        }
    )

    # Ratkowsky band for B. subtilis: Tmin 5 C, Tmax 52 C, optimum near 42 C.
    # source: docs/synthetic-corpus-sources.md §5 (temperature row); the band shape is EJ
    def temperature_factor(self, temp_c: float) -> float:
        """Return mu_max(T)/mu_max(37 C)."""
        return ratkowsky_factor(temp_c, t_min=5.0, t_max=52.0, c=0.25, t_ref=37.0)

    def assimilated_nitrogen_g_per_l(self, state: State) -> float:
        """Return nitrogen locked up in live biomass and intact secreted protein."""
        protein = state.p + state.species.get("protease", 0.0)
        return N_PER_G_BIOMASS * state.x + N_PER_G_PROTEIN * protein

    def free_nitrogen_g_per_l(self, state: State) -> float:
        """Return residual assimilable nitrogen (ammonium plus free amino nitrogen).

        An algebraic ledger rather than an integrated state: what was charged minus what is
        held in live cells and intact protein minus what left in samples. Lysis and product
        proteolysis therefore return their nitrogen to the pool, which is what the assay sees.
        """
        return self._free_nitrogen_g(state, state.v) / max(state.v, 1e-9)

    def ledger_pools(self, state: State) -> dict[str, float]:
        """Return the free-nitrogen pool in g N/L."""
        return {"nitrogen": self.free_nitrogen_g_per_l(state)}

    def ledger_flows(self, state: State) -> dict[str, dict[str, float]]:
        """Return the free nitrogen fed, locked up in growth and protein, and released, in grams.

        Lysis and proteolysis release what live biomass and intact protein held, as the
        algebraic pool counts it.
        """
        protein = ("product", "protease")
        return {
            "nitrogen": {
                "delivered": state.feed_l.get("glucose_feed", 0.0) * NITROGEN_FEED_G_PER_L,
                "consumed": N_PER_G_BIOMASS * state.formed.get("biomass", 0.0)
                + N_PER_G_PROTEIN * sum(state.formed.get(name, 0.0) for name in protein),
                "formed": N_PER_G_BIOMASS * state.consumed.get("biomass", 0.0)
                + N_PER_G_PROTEIN * sum(state.consumed.get(name, 0.0) for name in protein),
            }
        }

    def _free_nitrogen_g(self, state: State, volume_l: float) -> float:
        held = self.assimilated_nitrogen_g_per_l(state) * volume_l
        fed = state.feed_l.get("glucose_feed", 0.0) * NITROGEN_FEED_G_PER_L
        return max(self.initial_nitrogen_g + fed - self.sampled_nitrogen_g - held, 0.0)

    def _account_for_samples(self, state: State) -> None:
        """Charge nitrogen removed with sample volume to the ledger.

        The ledger has not yet been debited for the withdrawn volume, so its free mass
        is spread over the volume before withdrawal.
        """
        removed = state.sampled_l - self._last_sampled_l
        if removed <= 0.0:
            return
        self._last_sampled_l = state.sampled_l
        volume_before_l = state.v + removed
        free = self._free_nitrogen_g(state, volume_before_l) / volume_before_l
        self.sampled_nitrogen_g += (free + self.assimilated_nitrogen_g_per_l(state)) * removed

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates for the current state."""
        self._account_for_samples(state)
        glucose = state.species.get("glucose", 0.0)
        acetate = state.species.get("acetate", 0.0)
        acetoin = state.species.get("acetoin", 0.0)
        nitrogen = self.free_nitrogen_g_per_l(state)
        temp_f = self.temperature_factor(state.temp_c)
        ph_f = _ph_growth_factor(state.ph)
        # Acetate inhibits growth well above the 3 g/L the batch phase reaches.
        acetate_f = 1.0 / (1.0 + (acetate / 7.0) ** 2)  # engineering judgement
        nitrogen_f = nitrogen / (KS_NITROGEN_G_PER_L + nitrogen)
        capacity = temp_f * ph_f * acetate_f * ctx.lag_factor * ctx.o2_factor
        qs_max = QS_MAX_G_PER_G_H * (self.mu_max_ref / MU_MAX_REF_1_PER_H) * capacity
        qs_crit = (MU_OVERFLOW_THRESHOLD_1_PER_H / self.yxs + self.ms) * capacity
        qs = monod(glucose, qs_max, KS_GLUCOSE_G_PER_L) * nitrogen_f
        qs_ox = min(qs, qs_crit)
        qs_over = max(qs - qs_crit, 0.0)
        mu = max(qs_ox - self.ms, 0.0) * self.yxs + YIELD_OVERFLOW_G_PER_G * qs_over
        acetate_formed = ACETATE_YIELD_G_PER_G * qs_over
        acetoin_formed = ACETOIN_YIELD_G_PER_G * qs_over
        # Sluggish, glucose-repressed re-uptake; never runs to completion.
        q_acetate = (
            Q_ACETATE_MAX_G_PER_G_H
            * acetate
            / (KS_ACETATE_G_PER_L + acetate)
            / (1.0 + glucose / 0.3)
            * ctx.o2_factor
            * nitrogen_f
        )
        # Acetoin has no such block and is re-assimilated faster once glucose is limiting.
        q_acetoin = (
            Q_ACETOIN_MAX_G_PER_G_H
            * acetoin
            / (KS_ACETOIN_G_PER_L + acetoin)
            / (1.0 + glucose / 0.3)
            * ctx.o2_factor
            * nitrogen_f
        )
        mu += 0.30 * q_acetate + 0.38 * q_acetoin
        # Secretion switch: rises as nitrogen falls, fades with time spent under limitation.
        nitrogen_limitation = KS_NITROGEN_PRODUCTION_G_PER_L / (
            KS_NITROGEN_PRODUCTION_G_PER_L + nitrogen
        )
        age_h = state.custom.get("stationary_age_h", 0.0)
        q_product = (self.alpha * mu + self.beta * nitrogen_limitation) * math.exp(
            -age_h / TAU_SECRETION_H
        )
        q_protease = self.beta_protease * nitrogen_limitation * math.exp(-age_h / TAU_PROTEASE_H)
        # Secreted protein is built from glucose carbon, so secretion saturates on glucose.
        # Once glucose is gone the culture still respires acetoin and acetate but makes no
        # protein, and the shared substrate limiter in core.run_reactor no longer stalls those
        # pathways on an unmet protein glucose demand.
        glucose_f = monod(glucose, 1.0, KS_GLUCOSE_SECRETION_G_PER_L)
        q_product *= ctx.o2_factor * glucose_f
        q_protease *= ctx.o2_factor * glucose_f
        # Protein turnover: with no free nitrogen left, product nitrogen comes out of biomass.
        scarcity = KS_NITROGEN_TURNOVER_G_PER_L / (KS_NITROGEN_TURNOVER_G_PER_L + nitrogen)
        turnover = (N_PER_G_PROTEIN / N_PER_G_BIOMASS) * (q_product + q_protease) * scarcity
        death = turnover + BASAL_LYSIS_1_PER_H * scarcity
        protease_au = AU_PER_ML_PER_G_PER_L * state.species.get("protease", 0.0)
        degradation = self.degradation_rate * protease_au * state.p
        glucose_for_protein = (q_product + q_protease) / YPS_G_PER_G
        consumption = {"glucose": (qs + glucose_for_protein) * state.x}
        if q_acetate > 0.0:
            consumption["acetate"] = q_acetate * state.x
        if q_acetoin > 0.0:
            consumption["acetoin"] = q_acetoin * state.x
        production = {
            "product": q_product * state.x - degradation,
            "protease": q_protease * state.x + self.lysis_release * death * state.x,
            "peptides": degradation,
            "acetate": acetate_formed * state.x,
            "acetoin": acetoin_formed * state.x,
        }
        proton = PROTON_MMOL_PER_G_BIOMASS * mu * state.x
        proton += (acetate_formed - q_acetate) * state.x / ACETATE_MOLAR_MASS_G_PER_MMOL
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            degradation={"product": degradation},
            proton_mmol_per_l_h=proton,
            custom={"stationary_age_h": nitrogen_limitation},
        )

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """Exponential glucose feed, capped at the planned rate and glucose-throttled."""
        if state.time_h < self.feed_start_h:
            return {}
        if self.x_at_feed_start is None:
            self.x_at_feed_start = state.x
            self.v_at_feed_start = state.v
        qs_set = MU_SET_FEED_1_PER_H / self.yxs + self.ms
        exponential_g_h = (
            qs_set
            * self.x_at_feed_start
            * (self.v_at_feed_start or state.v)
            * math.exp(MU_SET_FEED_1_PER_H * (state.time_h - self.feed_start_h))
        )
        cap_g_h = ctx.planned["feed_rate_g_l_h"] * state.v
        glucose = state.species.get("glucose", 0.0)
        throttle = 1.0 / (1.0 + (glucose / GLUCOSE_CONTROL_G_PER_L) ** 3)
        ramp = 1.0 - math.exp(-(state.time_h - self.feed_start_h) / FEED_RAMP_H)
        demand_g_h = min(exponential_g_h, cap_g_h) * throttle * ramp
        return {"glucose_feed": demand_g_h / GLUCOSE_FEED_G_PER_L}

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """No bolus additions."""
        return {}

    def temperature_setpoint(self, time_h: float, ctx: Context) -> float:
        """One setpoint for the whole run; there is no production temperature shift."""
        return ctx.planned["temperature_c"]

    def columns(self, state: State, rates: Rates, ctx: Context) -> dict[str, float]:
        """Return the Bacillus specific columns."""
        # Harvest sampling still removes nitrogen even though physiology stops there.
        if ctx.dt_h == 0.0:
            self._account_for_samples(state)
        t = state.time_h
        protease_au = AU_PER_ML_PER_G_PER_L * state.species.get("protease", 0.0)
        glucose_consumed_g = (
            self.initial_glucose_g
            + state.delivered_kg.get("glucose", 0.0) * 1000.0
            - state.species.get("glucose", 0.0) * state.v
        )
        biomass_gain_g = state.x * state.v - self.initial_biomass_g
        foam = bounded(0.05 + 0.010 * state.p + 0.05 * protease_au, 0.0, 0.9)
        return {
            "OD 600": state.x * OD_PER_G_DCW,
            "Dry Cell Weight (g/L)": state.x,
            "Product Concentration (g/L)": state.p,
            "Glucose Delivered (kg)": state.delivered_kg.get("glucose", 0.0),
            "Glucose (g/L)": state.species.get("glucose", 0.0),
            "Total Nitrogen (g/L)": self.free_nitrogen_g_per_l(state),
            "Acetate (g/L)": state.species.get("acetate", 0.0),
            "Protease Activity (AU/mL)": protease_au,
            "Foam Proxy": foam,
            "Productivity (g/L/h)": state.p / t if t > 0 else 0.0,
            "Yield (%)": 100.0 * max(biomass_gain_g, 0.0) / max(glucose_consumed_g, 1e-9),
        }


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate a coherent Bacillus secreted-enzyme fed-batch run."""
    rng = np.random.default_rng(recipe.seed)
    planned = resolve_planned(recipe, DEFAULTS)
    spread = 2.0 if recipe.anomaly_profile == "process_development" else 1.0
    clone_qp, clone_protease = CLONES.get(
        planned["clone"],
        (
            label_modifier(planned["clone"], "bacillus-qp", 0.25),
            label_modifier(planned["clone"], "bacillus-protease", 0.2),
        ),
    )
    medium_glucose, medium_nitrogen, medium_qp, medium_protease = MEDIA.get(
        planned["medium"],
        (
            30.0,
            3.0 * label_modifier(planned["medium"], "bacillus-nitrogen", 0.2),
            label_modifier(planned["medium"], "bacillus-qp", 0.08),
            label_modifier(planned["medium"], "bacillus-protease", 0.08),
        ),
    )
    ph_secretion = _ph_secretion_factor(planned["ph_setpoint"])
    ph_activity = _ph_activity_factor(planned["ph_setpoint"])
    mu_max = MU_MAX_REF_1_PER_H * float(rng.normal(1.0, 0.030 * spread))
    yxs = YXS_G_PER_G * float(rng.normal(1.0, 0.025 * spread))
    alpha = ALPHA_G_PER_G * clone_qp * medium_qp * float(rng.normal(1.0, 0.05 * spread))
    beta = BETA_G_PER_G_H * clone_qp * medium_qp * float(rng.normal(1.0, 0.05 * spread))
    # One run-level secretion factor drives both the directly secreted protease and the
    # protease released on lysis, so replicates differ by more than assay noise. 5 % here
    # gives a 6-7 % CV on peak protease over ten seeds (the degradation loop amplifies it
    # and pushes titer the other way); 10 % gave 13 %, wider than the 5-8 % target.
    protease_lot = float(rng.normal(1.0, 0.05 * spread))
    beta_protease = BETA_PROTEASE_G_PER_G_H * clone_protease * medium_protease * ph_secretion
    beta_protease *= protease_lot
    lysis_release = LYSIS_PROTEASE_G_PER_G * clone_protease * ph_secretion * protease_lot
    degradation_rate = K_DEGRADATION_PER_AU_H * ph_activity
    if recipe.anomaly_profile == "underperforming":
        # Wild-type protease burden: a seed train that carried the un-deleted aprE/nprE host.
        beta_protease *= 1.6
        lysis_release *= 1.6
        degradation_rate *= 1.3
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.2 * spread))
    if recipe.anomaly_profile == "process_development":
        feed_start += 0.15 * recipe.feed_start_h  # deliberate late feed start
    family = BacillusFamily(
        planned=planned,
        mu_max_ref=mu_max,
        yxs=yxs,
        ms=MAINTENANCE_G_PER_G_H,
        alpha=alpha,
        beta=beta,
        beta_protease=beta_protease,
        lysis_release=lysis_release,
        degradation_rate=degradation_rate,
        feed_start_h=feed_start,
    )
    config = microbial_reactor_config(
        recipe.scale_l,
        planned,
        kla_max_1_per_h=700.0,  # engineering judgement: high-shear enzyme fermenter
        airflow_min_vvm=0.7,
        airflow_max_vvm=1.8,
        o2_enrichment_max_fraction=0.6,
        do_output_rate_per_h=0.6,
        do_ki_per_h=0.10,
        buffer_capacity_mmol_per_l_ph=30.0,
        base_molarity=BASE_MOLARITY,
        base_density_kg_per_l=BASE_DENSITY_KG_PER_L,
    )
    family.initial_glucose_g = medium_glucose * config.initial_volume_l
    family.initial_nitrogen_g = medium_nitrogen * config.initial_volume_l
    family.initial_biomass_g = planned["inoculum_density"] * config.initial_volume_l
    result = run_reactor(
        recipe,
        family,
        config,
        {
            "glucose_feed": FeedSolution(
                "glucose_feed",
                {"glucose": GLUCOSE_FEED_G_PER_L},
                GLUCOSE_FEED_DENSITY_KG_PER_L,
            )
        },
        planned=planned,
        rng=rng,
        initial_species={
            "glucose": medium_glucose,
            "acetate": 0.0,
            "acetoin": 0.0,
            "lysate": 0.0,
            "protease": 0.0,
            "peptides": 0.0,
        },
        initial_biomass=planned["inoculum_density"],
        initial_custom={"stationary_age_h": 0.0},
        lag_h=BATCH_LAG_H,
        sampling_profile="microbial",
        batch_end_h=feed_start,
        event_times_h=(feed_start,),
    )
    rows = result.rows
    final = rows[-1]
    family.initial_biomass_g = rows[0]["Dry Cell Weight (g/L)"] * config.initial_volume_l
    audit = clean_trajectory_carbon_audit(
        rows,
        substrate_columns={"Glucose (g/L)": "glucose", "Acetate (g/L)": "acetate"},
        delivered_columns={"Glucose Delivered (kg)": "glucose"},
        biomass_column="Dry Cell Weight (g/L)",
        biomass_g_per_unit=1.0,
        product_column="Product Concentration (g/L)",
        product_compound="protein",
    )
    depletion_h = next(
        (r["Time (h)"] for r in rows if r["Glucose (g/L)"] < 0.5 and r["Time (h)"] > 1.0),
        recipe.duration_h,
    )
    growth_rows = [
        r
        for r in reporting_grid_rows(rows, recipe.dt_h * max(1, round(0.2 / recipe.dt_h)))
        if 2.5 <= r["Time (h)"] <= min(depletion_h, feed_start)
    ]
    fit = fit_exponential_phase(
        [r["Time (h)"] for r in growth_rows],
        [r["Dry Cell Weight (g/L)"] for r in growth_rows],
        min_points=6,
    )
    nitrogen_limitation_h = next(
        (r["Time (h)"] for r in rows if r["Total Nitrogen (g/L)"] < NITROGEN_LIMIT_G_PER_L),
        recipe.duration_h,
    )
    titers = [r["Product Concentration (g/L)"] for r in rows]
    peak_idx = int(np.argmax(titers))
    peak_titer = titers[peak_idx]
    loss_fraction = (peak_titer - final["Product Concentration (g/L)"]) / max(peak_titer, 1e-9)
    protease = [r["Protease Activity (AU/mL)"] for r in rows]
    rq = rq_series(rows)
    batch_rq = [v for t, v in rq if 2.0 <= t < min(depletion_h, feed_start)]
    feed_rq = [v for t, v in rq if feed_start <= t < nitrogen_limitation_h]
    production_rq = [v for t, v in rq if t >= nitrogen_limitation_h]
    feed_rows = [r for r in rows if r["Time (h)"] >= feed_start]
    delivered_feed_kg = (
        feed_rows[-1]["Glucose Delivered (kg)"] - feed_rows[0]["Glucose Delivered (kg)"]
    )
    feed_hours = max(feed_rows[-1]["Time (h)"] - feed_rows[0]["Time (h)"], 1e-9)
    mean_feed_g_l_h = (
        delivered_feed_kg
        * 1000.0
        / feed_hours
        / max(window_mean(feed_rows, "Vessel Volume (L)", feed_start, recipe.duration_h), 1e-9)
    )
    recorded = {
        **result.recorded,
        "feed_rate_g_l_h": round(mean_feed_g_l_h, 3),
        "inoculum_density": round(rows[0]["Dry Cell Weight (g/L)"], 4),
        "clone": planned["clone"],
        "medium": planned["medium"],
    }
    recorded.pop("production_temperature_c", None)
    recorded.pop("temperature_shift_h", None)
    signatures = {
        "mu_max_fit_1_per_h": round(fit["mu_1_per_h"], 4),
        "doubling_time_h": round(fit["doubling_time_h"], 3),
        "exponential_phase_r2": round(fit["r2"], 5),
        "exponential_window_h": [round(fit["start_h"], 2), round(fit["end_h"], 2)],
        "lag_h": round(BATCH_LAG_H * result.calibration["lag_factor"], 3),
        "batch_glucose_depletion_h": round(depletion_h, 2),
        "nitrogen_limitation_h": round(nitrogen_limitation_h, 2),
        "max_protease_au_per_ml": round(max(protease), 4),
        "titer_peak_g_per_L": round(peak_titer, 3),
        "titer_peak_h": round(rows[peak_idx]["Time (h)"], 2),
        "titer_loss_after_peak_fraction": round(loss_fraction, 4),
        "max_acetate_g_per_L": round(max(r["Acetate (g/L)"] for r in rows), 3),
        "final_acetate_g_per_L": round(final["Acetate (g/L)"], 3),
        "rq_mean_batch": round(float(np.mean(batch_rq)), 3) if batch_rq else None,
        "rq_mean_feed": round(float(np.mean(feed_rq)), 3) if feed_rq else None,
        "rq_mean_production": round(float(np.mean(production_rq)), 3) if production_rq else None,
        "peak_our_mmol_per_l_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 2),
        "min_do_percent": round(min(r["DO (%)"] for r in rows if r["Time (h)"] > 2.0), 2),
        "max_co2_offgas_percent": round(max(r["CO2 (%)"] for r in rows), 3),
        "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
        "sample_count": len(result.sample_times_h),
    }
    truth_metrics = {
        "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
        "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
        "max_protease_AU_per_mL": round(max(protease), 4),
        "max_foam_proxy": round(max(r["Foam Proxy"] for r in rows), 3),
        "peak_product_g_per_L": round(peak_titer, 3),
        "productivity_g_per_L_per_h": round(final["Productivity (g/L/h)"], 4),
        "max_acetate_g_per_L": round(max(r["Acetate (g/L)"] for r in rows), 3),
        "nitrogen_limitation_h": round(nitrogen_limitation_h, 2),
        "Yxs_observed_g_per_g": round(_observed_yield(rows), 4),
        **biomass_yields(result.balance["species_ledger"], ("glucose",)),
    }
    return CleanSimulation(
        rows=round_rows(rows),
        parameters={
            "mu_max_1_per_h": round(mu_max, 4),
            "Ks_g_per_L": KS_GLUCOSE_G_PER_L,
            "Yxs_g_per_g": round(yxs, 4),
            "ms_g_per_g_per_h": MAINTENANCE_G_PER_G_H,
            "alpha_g_per_g": round(alpha, 5),
            "beta_g_per_g_per_h": round(beta, 6),
            "beta_protease_g_per_g_per_h": round(beta_protease, 8),
            "lysis_protease_g_per_g": round(lysis_release, 6),
            "degradation_per_au_per_h": round(degradation_rate, 6),
            "qs_max_g_per_g_per_h": QS_MAX_G_PER_G_H,
            "initial_nitrogen_g_per_L": medium_nitrogen,
            "feed_start_h": round(feed_start, 3),
            "clone_modifiers": [clone_qp, clone_protease],
            "medium_modifiers": [medium_glucose, medium_nitrogen, medium_qp, medium_protease],
            "ph_modifiers": [round(ph_secretion, 4), round(ph_activity, 4)],
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={
            **result.balance,
            "clean_trajectory_carbon_audit": {k: round(v, 6) for k, v in audit.items()},
        },
        phases=default_phases(
            recipe, production_start_h=nitrogen_limitation_h, feed_start_h=feed_start
        ),
        events=default_events(
            recipe,
            feed_start_h=feed_start,
            production_start_h=nitrogen_limitation_h,
            production_event_type="production_start",
            production_description="Nitrogen limitation production transition",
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
            "production_start_h": round(nitrogen_limitation_h, 3),
        },
        signatures=signatures,
        assay_plan={
            "Product Concentration (g/L)": {"from_h": recipe.induction_h},
            "Productivity (g/L/h)": {"from_h": recipe.induction_h},
            "Yield (%)": {"from_h": recipe.feed_start_h},
            "Protease Activity (AU/mL)": {"from_h": recipe.feed_start_h},
        },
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
