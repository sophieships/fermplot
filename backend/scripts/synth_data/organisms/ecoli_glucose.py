"""E. coli glucose fed-batch simulator."""

from __future__ import annotations

import math

import numpy as np

from scripts.synth_data.kinetics import feed_rate_l_per_h, gas_outlet_fractions, monod
from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms.parametric import (
    CleanSimulation,
    default_events,
    default_phases,
    standard_groups,
)

GLUCOSE_MOLAR_MASS_G_PER_MOL = 180.156
CARBON_MOLAR_MASS_G_PER_MOL = 12.011
GLUCOSE_CARBON_MOL_PER_MOL = 6.0
BIOMASS_CARBON_FRACTION_G_PER_G = 0.488
PRODUCT_CARBON_FRACTION_G_PER_G = 0.53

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


def simulate_clean(recipe: RunRecipe) -> CleanSimulation:
    """Simulate a coherent E. coli glucose fed-batch run."""
    rng = np.random.default_rng(recipe.seed)
    mu_max = recipe.mu_max_1_per_h * float(rng.normal(1.0, 0.035))
    yxs = recipe.yxs_g_per_g * float(rng.normal(1.0, 0.025))
    alpha = recipe.alpha_g_per_g * float(rng.normal(1.0, 0.04))
    beta = recipe.beta_g_per_g_h * float(rng.normal(1.0, 0.06))
    feed_start = recipe.feed_start_h + float(rng.normal(0.0, 0.25))
    induction = recipe.induction_h + float(rng.normal(0.0, 0.2))

    x_g_l = 0.28
    s_g_l = 20.0
    p_g_l = 0.0
    volume_l = 2.0
    glucose_delivered_g = 0.0
    feed_delivered_l = 0.0
    base_weight_kg = 0.0
    substrate_uptake_g = 0.0
    byproduct_carbon_mol = 0.0
    rows: list[dict[str, float]] = []

    steps = int(recipe.duration_h / recipe.dt_h) + 1
    for idx in range(steps):
        time_h = round(idx * recipe.dt_h, 6)
        induced = time_h >= induction
        effective_mu_max = mu_max * (0.42 if induced else 1.0)
        capacity_factor = max(0.02, 1.0 - x_g_l / 45.0)
        mu = monod(s_g_l, effective_mu_max, recipe.ks_g_per_l) * capacity_factor
        feed_l_h = feed_rate_l_per_h(time_h, feed_start)
        dilution = feed_l_h / max(volume_l, 1e-9)
        growth_uptake = (mu / yxs) * x_g_l
        maintenance_uptake = recipe.maintenance_g_per_g_h * x_g_l
        desired_uptake = growth_uptake + maintenance_uptake
        max_uptake = max(
            0.0,
            s_g_l / recipe.dt_h + feed_l_h * 500.0 / max(volume_l, 1e-9) - dilution * s_g_l,
        )
        substrate_uptake = min(desired_uptake, max_uptake)
        actual_maintenance = min(maintenance_uptake, substrate_uptake)
        actual_growth_uptake = max(0.0, substrate_uptake - actual_maintenance)
        actual_mu = actual_growth_uptake * yxs / max(x_g_l, 1e-9)
        product_rate = alpha * actual_mu * x_g_l + (beta * x_g_l if induced else 0.0)
        rq = 1.0 + (0.18 if s_g_l > 2.0 and actual_mu > 0.45 else 0.0)
        substrate_carbon_mmol_l_h = (
            substrate_uptake
            / GLUCOSE_MOLAR_MASS_G_PER_MOL
            * GLUCOSE_CARBON_MOL_PER_MOL
            * 1000.0
        )
        biomass_carbon_mmol_l_h = (
            actual_mu
            * x_g_l
            * BIOMASS_CARBON_FRACTION_G_PER_G
            / CARBON_MOLAR_MASS_G_PER_MOL
            * 1000.0
        )
        biomass_decay_carbon_mmol_l_h = (
            0.012
            * x_g_l
            * float(induced)
            * BIOMASS_CARBON_FRACTION_G_PER_G
            / CARBON_MOLAR_MASS_G_PER_MOL
            * 1000.0
        )
        product_carbon_mmol_l_h = (
            product_rate
            * PRODUCT_CARBON_FRACTION_G_PER_G
            / CARBON_MOLAR_MASS_G_PER_MOL
            * 1000.0
        )
        unretained_carbon_mmol_l_h = max(
            0.0,
            substrate_carbon_mmol_l_h
            + biomass_decay_carbon_mmol_l_h
            - biomass_carbon_mmol_l_h
            - product_carbon_mmol_l_h,
        )
        byproduct_fraction = 0.08 + (0.04 if s_g_l > 2.0 and actual_mu > 0.45 else 0.0)
        byproduct_carbon_mmol_l_h = unretained_carbon_mmol_l_h * byproduct_fraction
        cer = unretained_carbon_mmol_l_h - byproduct_carbon_mmol_l_h
        our = cer / rq if rq > 0 else cer
        air_l_min = max(1.0, 10.0 * volume_l)
        y_o2_out, y_co2_out = gas_outlet_fractions(
            our_mmol_per_l_h=our,
            cer_mmol_per_l_h=cer,
            air_l_per_min=air_l_min,
            volume_l=volume_l,
        )
        gas_noise = 0.01 * math.sin(time_h * 0.73 + recipe.seed)
        y_o2_out = max(0.0, min(0.2095, y_o2_out + (0.2095 - y_o2_out) * gas_noise))
        y_co2_out = max(0.0004, y_co2_out + (y_co2_out - 0.0004) * gas_noise * 0.5)
        do_uncontrolled = 100.0 - our * 0.42
        agitation = min(1200.0, 300.0 + max(0.0, 30.0 - do_uncontrolled) * 24.0)
        do_percent = max(8.0, min(105.0, do_uncontrolled + (agitation - 300.0) * 0.045))
        acid_load = max(0.0, rq - 1.0) * x_g_l * 0.0025
        base_weight_kg += acid_load * recipe.dt_h
        ph = 7.0 + 0.025 * math.sin(time_h * 3.1) - acid_load * 0.35
        temp_c = 37.0 + 0.02 * min(our / 250.0, 1.5)
        product_kg = p_g_l * volume_l / 1000.0
        productivity = p_g_l / time_h if time_h > 0 else 0.0
        yield_percent = 100.0 * (x_g_l * volume_l - 0.28 * 2.0) / max(
            glucose_delivered_g + 20.0 * 2.0 - s_g_l * volume_l,
            1e-9,
        )
        rows.append(
            {
                "Time (h)": time_h,
                "OD 600": x_g_l / 0.4,
                "Product (kg)": product_kg,
                "DO (%)": do_percent,
                "Glucose Delivered (kg)": glucose_delivered_g / 1000.0,
                "Feed Delivered (kg)": feed_delivered_l,
                "CER (mmol/L*hr)": cer,
                "OUR (mmol/L*hr)": our,
                "Outlet O2 Fraction": y_o2_out,
                "Outlet CO2 Fraction": y_co2_out,
                "Vessel Weight (kg)": volume_l,
                "pH": ph,
                "Temperature (C)": temp_c,
                "Agitation (RPM)": agitation,
                "Base Weight (kg)": base_weight_kg,
                "Vessel Volume (L)": volume_l,
                "Glucose (g/L)": s_g_l,
                "Dry Cell Weight (g/L)": x_g_l,
                "Product Concentration (g/L)": p_g_l,
                "Productivity (g/L/h)": productivity,
                "Yield (%)": yield_percent,
                "Byproduct Carbon (mol)": byproduct_carbon_mol,
            }
        )

        if idx == steps - 1:
            break

        dx = (
            actual_mu * x_g_l - 0.012 * x_g_l * float(induced) - dilution * x_g_l
        ) * recipe.dt_h
        ds = (
            -substrate_uptake
            + feed_l_h * 500.0 / max(volume_l, 1e-9)
            - dilution * s_g_l
        ) * recipe.dt_h
        dp = (product_rate - dilution * p_g_l) * recipe.dt_h
        dv = feed_l_h * recipe.dt_h
        substrate_uptake_g += substrate_uptake * volume_l * recipe.dt_h
        byproduct_carbon_mol += byproduct_carbon_mmol_l_h * volume_l * recipe.dt_h / 1000.0
        glucose_delivered_g += feed_l_h * 500.0 * recipe.dt_h
        feed_delivered_l += dv
        next_x = x_g_l + dx
        next_s = s_g_l + ds
        next_p = p_g_l + dp
        if min(next_x, next_s, next_p) < -1e-8:
            raise RuntimeError("Synthetic simulation attempted an impossible negative state.")
        x_g_l = max(0.0, next_x)
        s_g_l = max(0.0, next_s)
        p_g_l = max(0.0, next_p)
        volume_l += dv

    final = rows[-1]
    substrate_available = 20.0 * 2.0 + glucose_delivered_g
    substrate_remaining = final["Glucose (g/L)"] * final["Vessel Volume (L)"]
    substrate_consumed = max(substrate_available - substrate_remaining, 1e-9)
    biomass_gain = (
        final["Dry Cell Weight (g/L)"] * final["Vessel Volume (L)"] - 0.28 * 2.0
    )
    substrate_balance_residual = abs(
        substrate_available - substrate_remaining - substrate_uptake_g
    )
    carbon_audit = _independent_carbon_audit(rows)
    carbon_closure = carbon_audit["closure_fraction"]
    gas_closure = _gas_balance_residual(rows)
    mu_observed = _observed_mu_max(rows)

    phases = default_phases(recipe, production_start_h=recipe.induction_h)
    events = default_events(recipe, {"harvest": recipe.duration_h})
    series_groups = standard_groups(OFFLINE_METRICS, PROCESS_METRICS, ASSAY_METRICS)

    return CleanSimulation(
        rows=rows,
        parameters={
            "mu_max_1_per_h": round(mu_max, 4),
            "Ks_g_per_L": recipe.ks_g_per_l,
            "Yxs_g_per_g": round(yxs, 4),
            "ms_g_per_g_per_h": recipe.maintenance_g_per_g_h,
            "alpha_g_per_g": round(alpha, 4),
            "beta_g_per_g_per_h": round(beta, 4),
            "feed_start_h": round(feed_start, 3),
            "induction_h": round(induction, 3),
        },
        truth_metrics={
            "mu_max_observed_1_per_h": round(mu_observed, 4),
            "peak_OUR_mmol_per_L_per_h": round(max(r["OUR (mmol/L*hr)"] for r in rows), 3),
            "final_product_g_per_L": round(final["Product Concentration (g/L)"], 3),
            "Yxs_observed_g_per_g": round(biomass_gain / max(substrate_uptake_g, 1e-9), 4),
            "productivity_g_per_L_per_h": round(final["Productivity (g/L/h)"], 4),
            "max_dcw_g_per_L": round(max(r["Dry Cell Weight (g/L)"] for r in rows), 3),
        },
        balance={
            "carbon_closure_fraction": round(carbon_closure, 5),
            "gas_closure_fraction": round(gas_closure, 5),
            "volume_closure_l": 0.0,
            "substrate_consumed_g": round(substrate_consumed, 3),
            "substrate_uptake_integral_g": round(substrate_uptake_g, 3),
            "substrate_balance_residual_g": round(substrate_balance_residual, 6),
            "independent_carbon_audit": {
                key: round(value, 6) for key, value in carbon_audit.items()
            },
        },
        phases=phases,
        events=events,
        series_groups=series_groups,
    )


def _independent_carbon_audit(rows: list[dict[str, float]]) -> dict[str, float]:
    """Recompute carbon closure from emitted trajectory columns."""
    first = rows[0]
    final = rows[-1]
    initial_glucose_g = first["Glucose (g/L)"] * first["Vessel Volume (L)"]
    delivered_glucose_g = final["Glucose Delivered (kg)"] * 1000.0
    residual_glucose_g = final["Glucose (g/L)"] * final["Vessel Volume (L)"]
    input_carbon_mol = _glucose_carbon_mol(initial_glucose_g + delivered_glucose_g)
    residual_substrate_carbon_mol = _glucose_carbon_mol(residual_glucose_g)

    initial_biomass_g = first["Dry Cell Weight (g/L)"] * first["Vessel Volume (L)"]
    final_biomass_g = final["Dry Cell Weight (g/L)"] * final["Vessel Volume (L)"]
    biomass_carbon_mol = _fractional_carbon_mol(
        max(0.0, final_biomass_g - initial_biomass_g),
        BIOMASS_CARBON_FRACTION_G_PER_G,
    )
    product_carbon_mol = _fractional_carbon_mol(
        final["Product Concentration (g/L)"] * final["Vessel Volume (L)"],
        PRODUCT_CARBON_FRACTION_G_PER_G,
    )
    offgas_co2_carbon_mol = _offgas_co2_carbon_mol(rows)
    if "Byproduct Carbon (mol)" not in final:
        raise RuntimeError(
            "Carbon audit expected a 'Byproduct Carbon (mol)' trajectory field; "
            "the emitted clean simulation did not include it."
        )
    byproduct_carbon_mol = final["Byproduct Carbon (mol)"]
    accounted_carbon_mol = (
        residual_substrate_carbon_mol
        + biomass_carbon_mol
        + product_carbon_mol
        + offgas_co2_carbon_mol
        + byproduct_carbon_mol
    )
    closure_fraction = abs(input_carbon_mol - accounted_carbon_mol) / max(
        input_carbon_mol,
        1e-9,
    )
    return {
        "input_carbon_mol": input_carbon_mol,
        "residual_substrate_carbon_mol": residual_substrate_carbon_mol,
        "biomass_carbon_mol": biomass_carbon_mol,
        "product_carbon_mol": product_carbon_mol,
        "offgas_co2_carbon_mol": offgas_co2_carbon_mol,
        "byproduct_carbon_mol": byproduct_carbon_mol,
        "accounted_carbon_mol": accounted_carbon_mol,
        "closure_fraction": closure_fraction,
    }


def _glucose_carbon_mol(glucose_g: float) -> float:
    return glucose_g / GLUCOSE_MOLAR_MASS_G_PER_MOL * GLUCOSE_CARBON_MOL_PER_MOL


def _fractional_carbon_mol(mass_g: float, carbon_fraction_g_per_g: float) -> float:
    return mass_g * carbon_fraction_g_per_g / CARBON_MOLAR_MASS_G_PER_MOL


def _offgas_co2_carbon_mol(rows: list[dict[str, float]]) -> float:
    total = 0.0
    for previous, current in zip(rows, rows[1:]):
        dt_h = current["Time (h)"] - previous["Time (h)"]
        previous_rate = previous["CER (mmol/L*hr)"] * previous["Vessel Volume (L)"]
        total += previous_rate * dt_h / 1000.0
    return total


def _gas_balance_residual(rows: list[dict[str, float]]) -> float:
    """Return max OUR/CER reconstruction residual from outlet gas fractions."""
    residuals: list[float] = []
    for row in rows:
        volume_l = row["Vessel Volume (L)"]
        air_l_min = max(1.0, 10.0 * volume_l)
        molar_flow_per_l_h = (air_l_min / volume_l) * 60.0 / 22.4
        reconstructed_our = (
            (0.2095 - row["Outlet O2 Fraction"]) * molar_flow_per_l_h * 1000.0
        )
        reconstructed_cer = (
            (row["Outlet CO2 Fraction"] - 0.0004) * molar_flow_per_l_h * 1000.0
        )
        our_residual = abs(reconstructed_our - row["OUR (mmol/L*hr)"]) / max(
            row["OUR (mmol/L*hr)"],
            1e-9,
        )
        cer_residual = abs(reconstructed_cer - row["CER (mmol/L*hr)"]) / max(
            row["CER (mmol/L*hr)"],
            1e-9,
        )
        residuals.extend([our_residual, cer_residual])
    return max(residuals)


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
    return max(rates)
