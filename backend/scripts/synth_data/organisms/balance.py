"""Run balances the reactor core reports in every truth file."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.services.balance.kernel.elements import (
    ClosureTotals,
    ElementTerms,
    element_closure_from_terms,
)
from scripts.synth_data.organisms.chemistry import (
    AIR_CO2_FRACTION,
    AIR_O2_FRACTION,
    COMPOUNDS,
    GAS_MOL_PER_L_PER_H_PER_VVM,
    GAS_REFERENCE,
    biomass,
    compound_of,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from scripts.synth_data.organisms.core import Family, ReactorConfig, State

TERMS = ("initial", "formed", "consumed", "delivered", "withdrawn", "final")
ELEMENTS = ("carbon", "nitrogen", "electrons")
# The exported columns that show each pool's inventory, and the one that shows its delivery.
POOL_COLUMNS: dict[str, tuple[tuple[str, ...], str | None]] = {
    "biomass": (("Dry Cell Weight (g/L)", "Viable Cell Density (10^6 cells/mL)"), None),
    "product": (("Product Concentration (g/L)",), None),
    "glucose": (("Glucose (g/L)",), "Glucose Delivered (kg)"),
    "glycerol": (("Glycerol (g/L)",), "Glycerol Delivered (kg)"),
    "methanol": (("Methanol (g/L)",), "Methanol Delivered (kg)"),
    "amino_acids": (("Amino Acids (g/L)",), "Amino Acids Delivered (kg)"),
    "glutamine": (("Glutamine (mM)",), None),
    "lactose": (("Lactose (g/L)",), None),
    "acetate": (("Acetate (g/L)",), None),
    "lactate": (("Lactate (g/L)",), None),
    "ethanol": (("Ethanol (g/L)",), None),
    "ammonia": (("Ammonia (mM)",), None),
    "nitrogen": (("Total Nitrogen (g/L)",), None),
}
FLOW_COLUMNS = {"carbon_dioxide": "CER (mmol/L*hr)", "oxygen": "OUR (mmol/L*hr)"}
SAMPLED_VOLUME = "Sampled Volume (L)"


def pools(state: State, family: Family) -> dict[str, float]:
    """Return the concentration of every pool the run accounts as an amount.

    A family that keeps a pool outside ``state.species`` (a nitrogen pool integrated as a
    concentration or held as an algebraic remainder) reports it from ``ledger_pools(state)``
    in g/L, and that pool's run totals from ``ledger_flows(state)`` in grams.
    """
    ledger = getattr(family, "ledger_pools", None)
    return {
        "biomass": state.x,
        "product": state.p,
        **state.species,
        **(ledger(state) if ledger else {}),
    }


def reactor_balance(
    rows: list[dict[str, float]],
    state: State,
    family: Family,
    *,
    input_carbon: float,
    config: ReactorConfig,
) -> dict[str, Any]:
    """Return the volume, mass, carbon and gas closures of one integrated run."""
    cx = biomass().compound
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
    density = config.broth_density_kg_per_l * 1000.0
    removed_g = state.evaporated_l * 1000.0
    measured_end_g = rows[-1]["Vessel Volume (L)"] * density
    calculated_end_g = (
        (rows[0]["Vessel Volume (L)"] - state.sampled_l) * density
        + (
            rows[-1]["Feed Delivered (kg)"]
            - rows[0]["Feed Delivered (kg)"]
            + rows[-1]["Base Weight (kg)"]
            - rows[0]["Base Weight (kg)"]
        )
        * 1000.0
        + state.o2_mol * 31.998
        - state.co2_mol * 44.009
        - removed_g
    )
    return {
        "mass_closure": {
            "ratio": calculated_end_g / measured_end_g,
            "density_g_per_l": density,
            "removed_g": removed_g,
        },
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


def species_ledger(state: State, family: Family) -> dict[str, dict[str, float]]:
    """Return each pool's run amounts: inventory at start and end, and what moved it.

    Formed and consumed are the integrated rates, delivered is every feed and bolus
    addition and withdrawn is what samples removed, so per pool
    formed - consumed = final - initial - delivered + withdrawn wherever the family
    integrates the pool as an amount.
    """
    ledger: dict[str, dict[str, float]] = {}
    for name, amounts in _run_amounts(state, family).items():
        unit = family.biomass_amount_unit if name == "biomass" else "g"
        ledger[name] = {f"{term}_{unit}": _significant(amounts[term]) for term in TERMS}
    return ledger


def element_closure(state: State, family: Family) -> dict[str, Any]:
    """Return each element's run terms in moles per pool, and their simulated totals.

    The terms are those of a species balance: start and end inventory, delivered,
    withdrawn in samples and removed in the off-gas. Electrons count oxygen consumed as
    removed at 4 per mole. Nitrogen is null for a family with no nitrogen pool.
    """
    amounts = _run_amounts(state, family)
    biomass_definition = biomass()
    closure: dict[str, Any] = {
        "gas_reference": {
            **GAS_REFERENCE,
            "fraction_basis": "dry",
            "flow_basis": "dry gas at the reference temperature and pressure",
            "inlet_air_o2_fraction": AIR_O2_FRACTION,
            "inlet_co2_fraction": AIR_CO2_FRACTION,
        },
        "biomass": {
            "formula": biomass_definition.formula_text,
            "molar_mass_g_per_c_mol": biomass_definition.compound.molar_mass_g_per_mol,
            "ash_fraction": biomass_definition.formula.ash_fraction,
            "degree_of_reduction": biomass_definition.compound.degree_of_reduction,
            "amount_unit": family.biomass_amount_unit,
            "dry_mass_g_per_amount_unit": family.biomass_g_per_unit,
        },
    }
    has_nitrogen = bool(getattr(family, "ledger_flows", None))
    for element in ELEMENTS:
        if element == "nitrogen" and not has_nitrogen:
            closure[element] = None
            continue
        terms: dict[str, dict[str, float]] = {}
        for name, amount in amounts.items():
            weight = _element_per_unit(family, name, element)
            if weight:
                terms[name] = {
                    "start_mol": weight * amount["initial"],
                    "delivered_mol": weight * amount["delivered"],
                    "withdrawn_mol": weight * amount["withdrawn"],
                    "end_mol": weight * amount["final"],
                }
        if element == "carbon":
            terms["carbon_dioxide"] = {"removed_mol": state.co2_mol}
        if element == "electrons":
            terms["oxygen"] = {"removed_mol": 4.0 * state.o2_mol}
        pool_terms = {
            name: {term: _significant(value) for term, value in values.items()}
            for name, values in terms.items()
        }
        closure[element] = {"pools": pool_terms, "simulated": _totals(pool_terms, {})}
    return closure


def expected_closure(closure: dict[str, Any], exported: Iterable[str]) -> dict[str, Any]:
    """Return the closure with the totals a perfect reading of the exported columns gives.

    A pool's start, end and withdrawn terms are seen when one of its inventory columns
    is exported (withdrawn also needs the sampled volume), its delivered term when its
    delivery column is; off-gas terms need the CER or OUR column. Terms that are zero are
    never listed as unobserved.
    """
    exported = set(exported)
    unseen: dict[str, list[str]] = {}
    for element in ELEMENTS:
        for name, terms in (closure[element] or {"pools": {}})["pools"].items():
            for term in _unseen_terms(name, exported):
                if terms.get(f"{term}_mol") and term not in unseen.setdefault(name, []):
                    unseen[name].append(term)
    unseen = {name: terms for name, terms in sorted(unseen.items()) if terms}
    expected = {**closure, "unobserved_terms": unseen}
    for element in ELEMENTS:
        if closure[element] is not None:
            block = closure[element]
            expected[element] = {**block, "expected": _totals(block["pools"], unseen)}
    return expected


def _unseen_terms(name: str, exported: set[str]) -> list[str]:
    if name in FLOW_COLUMNS:
        return [] if FLOW_COLUMNS[name] in exported else ["delivered", "removed"]
    inventory, delivery = POOL_COLUMNS.get(name, ((), None))
    seen = any(column in exported for column in inventory)
    unseen = [] if seen else ["start", "end"]
    if delivery not in exported:
        unseen.append("delivered")
    if not seen or SAMPLED_VOLUME not in exported:
        unseen.append("withdrawn")
    return unseen


def _totals(
    pool_terms: dict[str, dict[str, float]], unseen: dict[str, list[str]]
) -> dict[str, float | None]:
    counted = {
        name: ElementTerms(
            **{
                f"{term}_mol": (
                    0.0 if term in unseen.get(name, ()) else values.get(f"{term}_mol", 0.0)
                )
                for term in ("start", "delivered", "withdrawn", "removed", "end")
            }
        )
        for name, values in pool_terms.items()
    }
    totals = element_closure_from_terms(counted)
    in_mol = _significant(sum(row.start_mol + row.delivered_mol for row in counted.values()))
    out_mol = _significant(sum(row.withdrawn_mol + row.removed_mol for row in counted.values()))
    accumulated_mol = _significant(sum(row.end_mol for row in counted.values()))
    ratio = totals.closure if isinstance(totals, ClosureTotals) else None
    return {
        "in_mol": in_mol,
        "out_mol": out_mol,
        "accumulated_mol": accumulated_mol,
        "unaccounted_mol": _significant(in_mol - out_mol - accumulated_mol),
        "closure": _significant(ratio) if ratio is not None else None,
    }


def _run_amounts(state: State, family: Family) -> dict[str, dict[str, float]]:
    flows_of = getattr(family, "ledger_flows", None)
    flows = flows_of(state) if flows_of else {}
    final = {name: conc * state.v for name, conc in pools(state, family).items()}
    if family.product_compound in state.species:
        del final["product"]
    return {
        name: {
            "initial": state.initial.get(name, 0.0),
            "formed": state.formed.get(name, 0.0),
            "consumed": state.consumed.get(name, 0.0),
            "delivered": state.delivered_kg.get(name, 0.0) * 1000.0,
            "withdrawn": state.withdrawn.get(name, 0.0),
            **flows.get(name, {}),
            "final": amount,
        }
        for name, amount in sorted(final.items())
    }


def _element_per_unit(family: Family, name: str, element: str) -> float:
    product = name == "product"
    compound = COMPOUNDS[family.product_compound] if product else compound_of(family, name)
    per_g = {
        "carbon": compound.carbon_mol_per_g,
        "nitrogen": compound.nitrogen_mol_per_g,
        "electrons": compound.electron_mol_per_g,
    }[element]
    return per_g * (family.biomass_g_per_unit if name == "biomass" else 1.0)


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
