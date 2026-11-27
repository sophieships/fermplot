"""Run balances the reactor core reports in every truth file."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from scripts.synth_data.organisms.chemistry import (
    AIR_CO2_FRACTION,
    COMPOUNDS,
    GAS_MOL_PER_L_PER_H_PER_VVM,
    compound_of,
)

if TYPE_CHECKING:
    from scripts.synth_data.organisms.core import Family, ReactorConfig, State


def pools(state: State) -> dict[str, float]:
    """Return the concentration of every pool the core integrates as an amount."""
    return {"biomass": state.x, "product": state.p, **state.species}


def reactor_balance(
    rows: list[dict[str, float]],
    state: State,
    family: Family,
    *,
    input_carbon: float,
    config: ReactorConfig,
) -> dict[str, Any]:
    """Return the volume, carbon and gas closures of one integrated run."""
    cx = COMPOUNDS["biomass"]
    cp = COMPOUNDS[family.product_compound]
    residual = {
        name: conc * state.v * compound_of(family, name).carbon_mol_per_g
        for name, conc in state.species.items()
    }
    biomass_c = state.x * family.biomass_g_per_unit * state.v * cx.carbon_mol_per_g
    product_c = state.p * state.v * cp.carbon_mol_per_g
    accounted = (
        sum(residual.values()) + biomass_c + product_c + state.co2_mol + state.sampled_carbon_mol
    )
    closure = abs(input_carbon - accounted) / max(input_carbon, 1e-9)
    expected_volume = (
        config.initial_volume_l
        + sum(state.feed_l.values())
        + state.base_l
        - state.sampled_l
        - state.evaporated_l
    )
    gas_closure = _gas_closure(rows)
    return {
        "vessel_capacity_l": config.vessel_capacity_l,
        "initial_working_volume_l": config.initial_volume_l,
        "maximum_working_volume_l": state.maximum_volume_l,
        "evaporated_volume_l": state.evaporated_l,
        "evaporation_fraction_per_h": config.evaporation_fraction_per_h,
        "evaporation_model": "engineering estimate; solvent-only fractional loss per hour",
        "sampled_volume_provenance": "cumulative physical withdrawal ledger; no sensor noise",
        "carbon_closure_fraction": round(closure, 5),
        "gas_closure_fraction": round(gas_closure, 5),
        "volume_closure_l": round(abs(expected_volume - state.v), 6),
        "carbon_input_mol": round(input_carbon, 5),
        "carbon_biomass_mol": round(biomass_c, 5),
        "carbon_product_mol": round(product_c, 5),
        "carbon_co2_mol": round(state.co2_mol, 5),
        "carbon_sampled_mol": round(state.sampled_carbon_mol, 5),
        "carbon_residual_mol": {k: round(v, 5) for k, v in residual.items()},
        "sampled_volume_l": round(state.sampled_l, 5),
        "base_volume_l": round(state.base_l, 5),
    }


def species_ledger(
    state: State, family: Family, initial_amounts: dict[str, float]
) -> dict[str, dict[str, float]]:
    """Return each pool's run amounts: inventory at start and end, and what moved it.

    Formed and consumed are the integrated rates, delivered is every feed and bolus
    addition and withdrawn is what samples removed, so per pool
    formed - consumed = final - initial - delivered + withdrawn.
    """
    final_amounts = {name: conc * state.v for name, conc in pools(state).items()}
    if family.product_compound in state.species:
        del final_amounts["product"]
    ledger: dict[str, dict[str, float]] = {}
    for name, final in sorted(final_amounts.items()):
        unit = family.biomass_amount_unit if name == "biomass" else "g"
        amounts = {
            "initial": initial_amounts.get(name, 0.0),
            "formed": state.formed.get(name, 0.0),
            "consumed": state.consumed.get(name, 0.0),
            "delivered": state.delivered_kg.get(name, 0.0) * 1000.0,
            "withdrawn": state.withdrawn.get(name, 0.0),
            "final": final,
        }
        ledger[name] = {f"{term}_{unit}": _significant(value) for term, value in amounts.items()}
    return ledger


def _significant(value: float) -> float:
    # Significant digits, not decimals: milligram pools sit beside kilograms of glucose.
    return float(f"{value:.10g}")


def _gas_closure(rows: list[dict[str, float]]) -> float:
    """Return the worst relative OUR/CER reconstruction residual from rounded off-gas."""
    worst = 0.0
    for row in rows:
        if row["OUR (mmol/L*hr)"] < 5.0:
            continue
        n_in = row["Airflow (vvm)"] * GAS_MOL_PER_L_PER_H_PER_VVM
        y_o2_in = row["Inlet O2 Fraction"]
        y_o2 = row["O2 (%)"] / 100.0
        y_co2 = row["CO2 (%)"] / 100.0
        inert = n_in * (1.0 - y_o2_in - AIR_CO2_FRACTION)
        n_out = inert / max(1.0 - y_o2 - y_co2, 1e-9)
        our = (n_in * y_o2_in - n_out * y_o2) * 1000.0
        cer = (n_out * y_co2 - n_in * AIR_CO2_FRACTION) * 1000.0
        worst = max(
            worst,
            abs(our - row["OUR (mmol/L*hr)"]) / row["OUR (mmol/L*hr)"],
            abs(cer - row["CER (mmol/L*hr)"]) / max(row["CER (mmol/L*hr)"], 1e-9),
        )
    return worst
