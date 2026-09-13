"""E. coli glucose fed-batch with induced recombinant protein on the mechanistic core.

Growth follows Monod kinetics with a Ratkowsky temperature band, acetate overflow above a
critical glucose uptake rate (Korz-style), acetate reassimilation under glucose limitation,
induction burden that scales with inducer concentration, and Luedeking-Piret product
formation whose soluble fraction falls with temperature and inducer (inclusion bodies).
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
    ReactorConfig,
    State,
    fit_exponential_phase,
    independent_carbon_audit,
    label_modifier,
    microbial_reactor_config,
    monod,
    q10_factor,
    ratkowsky_factor,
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
# Medium modifiers: (initial glucose g/L, yield factor, mu factor); M1 is the current process.
# engineering judgement
MEDIA: dict[str, tuple[float, float, float]] = {
    "M1": (20.0, 1.0, 1.0),
    "M2": (18.0, 1.05, 1.06),
    "M3": (15.0, 1.1, 1.12),
}
OD_PER_G_DCW = 1.0 / 0.4  # source: TODO L1 (0.36-0.45 g DCW per OD600 unit)
GLUCOSE_FEED_G_PER_L = 500.0
BATCH_LAG_H = 1.0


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
    x_at_feed_start: float | None = None
    v_at_feed_start: float | None = None
    product_compound: str = "protein"
    biomass_g_per_unit: float = 1.0
    dead_species: str = "lysate"
    hidden_species: frozenset[str] = frozenset({"lysate", "inclusion_bodies"})
    species_compounds: dict[str, str] = field(
        default_factory=lambda: {"lysate": "biomass", "inclusion_bodies": "protein"}
    )

    # Ratkowsky band for E. coli: Tmin 5.6 C, Tmax 47 C. source: TODO L1 (Ratkowsky 1983)
    def temperature_factor(self, temp_c: float) -> float:
        """Return mu_max(T)/mu_max(37 C)."""
        return ratkowsky_factor(temp_c, t_min=5.6, t_max=47.0, c=0.22, t_ref=37.0)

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

    def respiratory_capacity(self, inducer_mm: float, temp_c: float) -> float:
        """Return the fraction of respiratory capacity kept after induction.

        Strong induction at high temperature diverts capacity to product synthesis while
        glucose uptake continues, which is the acetate-after-induction mechanism and the
        deliberate temperature x inducer interaction. engineering judgement
        """
        strength = q10_factor(temp_c, t_ref=37.0, q10=1.5)
        return 1.0 - 0.97 * self.burden_sensitivity * strength * inducer_mm / (0.1 + inducer_mm)

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates for the current state."""
        s = state.species.get("glucose", 0.0)
        acetate = state.species.get("acetate", 0.0)
        temp_f = self.temperature_factor(state.temp_c)
        inducer = ctx.planned["inducer_mm"] * ctx.calibration["inducer_factor"]
        induced = self.induced(state.time_h)
        burden = self.burden(inducer, state.temp_c) if induced else 1.0
        # Glucose uptake capacity scales with the oxidative mu_max; the respiratory capacity
        # (qs_crit) is what overflow metabolism exceeds (Xu, Jahic & Enfors 1999 structure).
        # source: TODO L1 (qs_max ~1.5, qs_crit ~1.2 g/g/h at 37 C; overflow biomass yield 0.15)
        # Acetate inhibits uptake and growth (Ki 6 g/L, second order on uptake).
        # source: TODO L1 (Luli & Strohl 1990)
        acetate_factor = 1.0 / (1.0 + (acetate / 6.0) ** 2)
        growth_factor = temp_f * ctx.lag_factor * ctx.o2_factor * acetate_factor
        qs_max = (self.mu_max_ref / 0.72) * 1.6 * growth_factor * burden
        qs_crit = (self.mu_max_ref / 0.72) * 1.3 * temp_f**0.3 * ctx.lag_factor * ctx.o2_factor
        qs_crit *= self.respiratory_capacity(inducer, state.temp_c) if induced else 1.0
        qs_crit *= acetate_factor
        qs = monod(s, qs_max, self.ks)
        qs_ox = min(qs, qs_crit)
        qs_over = max(qs - qs_crit, 0.0)
        mu_from_glucose = max(qs_ox - self.ms, 0.0) * self.yxs + 0.15 * qs_over
        acetate_formed = 0.5 * qs_over
        # Acetate reassimilation once glucose is limiting. engineering judgement
        q_ac = 0.06 * acetate / (0.4 + acetate) / (1.0 + s / 0.1) * ctx.o2_factor * burden
        mu_from_acetate = 0.35 * q_ac
        mu = mu_from_glucose + mu_from_acetate
        # Product: Luedeking-Piret with saturating inducer and temperature-dependent rate.
        qp_total = 0.0
        if induced:
            f_ind = inducer / (0.08 + inducer)
            f_temp = q10_factor(state.temp_c, t_ref=37.0, q10=2.3)
            qp_total = (self.alpha * mu + self.beta) * f_ind * f_temp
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
            death = 0.005 * (1.0 + 2.0 * inducer / (0.3 + inducer)) * q10_factor(
                state.temp_c, t_ref=37.0, q10=2.0
            )
        # Protons: ammonium assimilation (8.6 mmol H+ per g DCW) plus net acetate.
        proton = 8.6 * mu * state.x + (acetate_formed - q_ac) * state.x / 0.060052
        return Rates(
            mu=mu,
            death=death,
            consumption=consumption,
            production=production,
            proton_mmol_per_l_h=proton,
            saturation={"glucose": self.ks, "acetate": 0.4},
        )

    def soluble_fraction(self, temp_c: float, inducer_mm: float) -> float:
        """Return the soluble share of new product (inclusion bodies take the rest)."""
        base = max(0.3, min(0.95, 0.95 - 0.040 * (temp_c - 25.0)))
        interaction = 0.2 * inducer_mm / (0.3 + inducer_mm) * max(0.0, (temp_c - 30.0) / 7.0)
        return base * (1.0 - interaction)

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """Exponential glucose feed at mu_set 0.15 1/h, capped at the planned g/L/h."""
        if state.time_h < self.feed_start_h:
            return {}
        if self.x_at_feed_start is None:
            self.x_at_feed_start = state.x
            self.v_at_feed_start = state.v
        mu_set = 0.15
        qs_set = mu_set / self.yxs + self.ms
        exponential_g_h = (
            qs_set
            * self.x_at_feed_start
            * self.v_at_feed_start
            * math.exp(mu_set * (state.time_h - self.feed_start_h))
        )
        cap_g_h = ctx.planned["feed_rate_g_l_h"] * state.v
        return {"glucose_feed": min(exponential_g_h, cap_g_h) / GLUCOSE_FEED_G_PER_L}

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
            self.initial_glucose_g + state.delivered_kg.get("glucose", 0.0) * 1000.0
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
    medium_glucose, medium_yield, medium_mu = MEDIA.get(
        planned["medium"],
        (20.0, label_modifier(planned["medium"], "ecoli-yield", 0.05), 1.0),
    )
    mu_max = recipe.mu_max_1_per_h * clone_mu * medium_mu * float(rng.normal(1.0, 0.035))
    yxs = recipe.yxs_g_per_g * medium_yield * float(rng.normal(1.0, 0.025))
    alpha = recipe.alpha_g_per_g * clone_qp * float(rng.normal(1.0, 0.04))
    beta = recipe.beta_g_per_g_h * clone_qp * float(rng.normal(1.0, 0.06))
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.2))
    induction = recipe.induction_h + float(rng.normal(0.0, 0.15))
    planned["temperature_shift_h"] = induction if planned["temperature_shift_h"] == recipe.induction_h else planned["temperature_shift_h"]
    family = EcoliFamily(
        recipe=recipe,
        planned=planned,
        mu_max_ref=mu_max,
        ks=recipe.ks_g_per_l,
        yxs=yxs,
        ms=recipe.maintenance_g_per_g_h,
        alpha=alpha,
        beta=beta,
        qs_crit_ref=0.75,  # mu_crit 0.35 1/h at Yxs 0.48. source: TODO L1 (Korz 1995)
        burden_sensitivity=clone_burden,
        feed_start_h=feed_start,
        induction_h=induction,
    )
    config = microbial_reactor_config(recipe.scale_l, planned)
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
    )
    family.initial_biomass_g = result.rows[0]["Dry Cell Weight (g/L)"] * config.initial_volume_l
    rows = result.rows
    final = rows[-1]
    audit = independent_carbon_audit(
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
    growth_rows = [r for r in rows if 1.5 <= r["Time (h)"] <= min(depletion, feed_start)]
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
    feed_rows = [r for r in rows if feed_start <= r["Time (h)"] <= recipe.duration_h]
    delivered_feed = feed_rows[-1]["Glucose Delivered (kg)"] - feed_rows[0]["Glucose Delivered (kg)"]
    mean_feed_g_l_h = (
        delivered_feed * 1000.0 / (feed_rows[-1]["Time (h)"] - feed_rows[0]["Time (h)"])
        / window_mean(feed_rows, "Vessel Volume (L)", feed_start, recipe.duration_h)
    )
    recorded = {
        **result.recorded,
        "inducer_mm": round(inducer_actual, 4),
        "feed_rate_g_l_h": round(mean_feed_g_l_h, 3),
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
    phases = default_phases(recipe, production_start_h=recipe.induction_h)
    events = default_events(recipe, {"harvest": recipe.duration_h})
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
            "clone_modifiers": [clone_mu, clone_qp, clone_burden],
            "medium_modifiers": [medium_glucose, medium_yield, medium_mu],
            "kla_max_1_per_h": config.kla_max_1_per_h,
        },
        truth_metrics=truth_metrics,
        balance={
            **result.balance,
            "independent_carbon_audit": {k: round(v, 6) for k, v in audit.items()},
        },
        phases=phases,
        events=events,
        series_groups=standard_groups(OFFLINE_METRICS, process, assay),
        sample_times_h=result.sample_times_h,
        planned_conditions=planned,
        recorded_conditions=recorded,
        signatures=signatures,
        assay_plan={
            "Product Concentration (g/L)": {"from_h": recipe.induction_h},
            "Product (kg)": {"from_h": recipe.induction_h},
            "Productivity (g/L/h)": {"from_h": recipe.induction_h},
        },
    )


def _independent_carbon_audit(rows: list[dict[str, float]]) -> dict[str, float]:
    """Recompute carbon closure from emitted E. coli trajectory columns."""
    return independent_carbon_audit(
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
